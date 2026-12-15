"""Switches stored in the database and changed by the administrator in the bot."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AppSetting

OPEN_ACCESS = "open_access"
SLOTS_WARNED = "slots_warned"


async def get_text(session: AsyncSession, key: str) -> str | None:
    row = await session.get(AppSetting, key)
    return None if row is None else row.value


async def set_text(session: AsyncSession, key: str, value: str) -> None:
    row = await session.get(AppSetting, key)
    if row is None:
        session.add(AppSetting(key=key, value=value))
    else:
        row.value = value
    await session.commit()


async def get_bool(session: AsyncSession, key: str, default: bool) -> bool:
    """The stored value, or the default while the switch has never been touched."""
    value = await get_text(session, key)
    return default if value is None else value == "1"


async def set_bool(session: AsyncSession, key: str, value: bool) -> None:
    await set_text(session, key, "1" if value else "0")
