"""Fuel loads: creation, correction (with audit journal) and lookups."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Load, LoadEdit


async def add_load(
    session: AsyncSession,
    *,
    boiler_id: int,
    kg: Decimal,
    user_id: int,
    temp_c: float | None,
) -> Load:
    load = Load(
        boiler_id=boiler_id,
        kg=kg,
        user_id=user_id,
        temp_c=None if temp_c is None else Decimal(str(round(temp_c, 1))),
    )
    session.add(load)
    await session.commit()
    await session.refresh(load)
    return load


async def get_load(session: AsyncSession, load_id: int) -> Load | None:
    load = await session.get(Load, load_id)
    return None if load is None or load.is_deleted else load


async def recent_loads(
    session: AsyncSession, *, user_id: int | None, limit: int = 10
) -> list[Load]:
    """Latest loads; restricted to one author when user_id is given."""
    stmt = select(Load).where(Load.is_deleted.is_(False))
    if user_id is not None:
        stmt = stmt.where(Load.user_id == user_id)
    stmt = stmt.order_by(Load.loaded_at.desc(), Load.id.desc()).limit(limit)
    return list((await session.scalars(stmt)).all())


async def update_kg(
    session: AsyncSession, load: Load, new_kg: Decimal, editor_id: int
) -> None:
    session.add(
        LoadEdit(
            load_id=load.id,
            editor_id=editor_id,
            action=LoadEdit.ACTION_EDIT,
            old_kg=load.kg,
            new_kg=new_kg,
        )
    )
    load.kg = new_kg
    await session.commit()


async def delete_load(session: AsyncSession, load: Load, editor_id: int) -> None:
    """Soft-delete: the row stays for the audit trail but leaves all reports."""
    session.add(
        LoadEdit(
            load_id=load.id,
            editor_id=editor_id,
            action=LoadEdit.ACTION_DELETE,
            old_kg=load.kg,
            new_kg=None,
        )
    )
    load.is_deleted = True
    await session.commit()


async def recent_edits(session: AsyncSession, limit: int = 20) -> list[LoadEdit]:
    stmt = select(LoadEdit).order_by(LoadEdit.created_at.desc(), LoadEdit.id.desc()).limit(limit)
    return list((await session.scalars(stmt)).all())
