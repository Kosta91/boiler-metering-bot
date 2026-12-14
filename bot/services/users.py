"""User registry and role management."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import texts
from ..models import Role, User


def normalize_phone(raw: str | None) -> str | None:
    digits = re.sub(r"\D", "", raw or "")
    return digits or None


async def get(session: AsyncSession, user_id: int) -> User | None:
    return await session.get(User, user_id)


async def get_by_tg_id(session: AsyncSession, tg_id: int) -> User | None:
    return await session.scalar(select(User).where(User.tg_id == tg_id))


async def get_by_phone(session: AsyncSession, phone: str) -> User | None:
    return await session.scalar(select(User).where(User.phone == phone))


async def list_users(session: AsyncSession) -> list[User]:
    stmt = select(User).order_by(User.is_active.desc(), User.role, User.full_name)
    return list((await session.scalars(stmt)).all())


MAX_NAME_LENGTH = 128


async def sync_profile(
    session: AsyncSession, user: User, telegram_name: str | None, username: str | None
) -> None:
    """Keep the stored name and @username equal to the person's Telegram profile."""
    name = (telegram_name or "").strip()[:MAX_NAME_LENGTH]
    if texts.is_blank(name):
        name = ""
    username = (username or "").lstrip("@")[:64] or None
    changed = False
    if name and user.full_name != name:
        user.full_name = name
        changed = True
    if user.username != username:
        user.username = username
        changed = True
    if changed:
        await session.commit()


async def ensure_admin(
    session: AsyncSession, tg_id: int, full_name: str, username: str | None = None
) -> User:
    """Make sure an administrator listed in the environment exists and is active."""
    user = await get_by_tg_id(session, tg_id)
    if user is None:
        user = User(tg_id=tg_id, full_name=full_name, role=Role.ADMIN.value)
        session.add(user)
        await session.commit()
    elif user.role != Role.ADMIN.value or not user.is_active:
        user.role = Role.ADMIN.value
        user.is_active = True
        await session.commit()
    await sync_profile(session, user, full_name, username)
    return user


async def upsert(
    session: AsyncSession,
    *,
    tg_id: int | None,
    phone: str | None,
    full_name: str,
    role: Role,
) -> User:
    """Create a user or update the one matching the Telegram id / phone number.

    full_name comes from the shared contact, i.e. from the administrator's
    address book. It is only a placeholder for a user who has no name yet: the
    real name is the person's own Telegram profile name (see sync_profile).
    """
    user = None
    if tg_id is not None:
        user = await get_by_tg_id(session, tg_id)
    by_phone = await get_by_phone(session, phone) if phone else None
    if user is None:
        user = by_phone
    if user is None:
        user = User(tg_id=tg_id, phone=phone, full_name=full_name)
        session.add(user)
    else:
        if user.tg_id is None and tg_id is not None:
            user.tg_id = tg_id
        # Never steal a phone number that already belongs to another row
        if phone and (by_phone is None or by_phone.id == user.id):
            user.phone = phone
        if full_name and not user.full_name:
            user.full_name = full_name
    user.role = role.value
    user.is_active = True
    await session.commit()
    return user


async def bind_by_phone(
    session: AsyncSession, *, tg_id: int, phone: str, full_name: str, username: str | None = None
) -> User | None:
    """Attach a Telegram id to a user that was pre-registered by phone number."""
    user = await get_by_phone(session, phone)
    if user is None or not user.is_active or user.tg_id not in (None, tg_id):
        return None
    user.tg_id = tg_id
    await session.commit()
    await sync_profile(session, user, full_name, username)
    return user


async def register_open(
    session: AsyncSession, tg_id: int, full_name: str, username: str | None
) -> User | None:
    """Open access: give a newcomer the read-only role.

    Returns None for somebody the administrator has switched off: a disabled
    account must not come back by itself.
    """
    if await get_by_tg_id(session, tg_id) is not None:
        return None
    user = User(tg_id=tg_id, full_name="", role=Role.USER.value)
    session.add(user)
    await session.commit()
    await sync_profile(session, user, full_name, username)
    return user


async def claim_pending(session: AsyncSession, user: User, phone: str) -> bool:
    """Merge a record pre-registered by phone into an account that already exists.

    With open access a person added by phone number gets the plain "user" role
    on the first visit; sharing their own number then gives them the role the
    administrator assigned to that number.
    """
    pending = await get_by_phone(session, phone)
    if pending is None or pending.id == user.id or pending.tg_id is not None or not pending.is_active:
        return False
    role = pending.role
    await session.delete(pending)
    await session.flush()
    user.role = role
    user.phone = phone
    await session.commit()
    return True


async def set_role(session: AsyncSession, user: User, role: Role) -> None:
    user.role = role.value
    user.is_active = True
    await session.commit()


async def set_active(session: AsyncSession, user: User, active: bool) -> None:
    user.is_active = active
    await session.commit()
