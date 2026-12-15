"""Boilers and houses: the registry an administrator maintains in the bot."""

from __future__ import annotations

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Boiler, House, Load, LoadNorm, Premise
from ..parsing import normalize_code
from . import schedule


class RegistryError(ValueError):
    NAME = "name"
    DUPLICATE = "duplicate"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _clean(raw: str) -> str:
    code = normalize_code(raw)
    if code is None:
        raise RegistryError(RegistryError.NAME)
    return code


# --- boilers -----------------------------------------------------------------
async def list_boilers(session: AsyncSession, include_archived: bool = False) -> list[Boiler]:
    stmt = select(Boiler).order_by(Boiler.id)
    if not include_archived:
        stmt = stmt.where(Boiler.is_active.is_(True))
    return list((await session.scalars(stmt)).all())


async def get_boiler(session: AsyncSession, boiler_id: int) -> Boiler | None:
    """An active boiler by id (archived ones are not offered anywhere)."""
    boiler = await session.get(Boiler, boiler_id)
    return boiler if boiler is not None and boiler.is_active else None


async def boiler_by_code(session: AsyncSession, code: str) -> Boiler | None:
    stmt = select(Boiler).where(Boiler.code == code, Boiler.is_active.is_(True))
    return await session.scalar(stmt)


async def create_boiler(session: AsyncSession, raw_name: str) -> Boiler:
    """Create a boiler; an archived boiler with the same name is brought back."""
    code = _clean(raw_name)
    existing = await session.scalar(select(Boiler).where(Boiler.code == code))
    if existing is not None:
        if existing.is_active:
            raise RegistryError(RegistryError.DUPLICATE)
        existing.is_active = True
        await session.commit()
        await session.refresh(existing)
        return existing
    boiler = Boiler(code=code)
    session.add(boiler)
    await session.commit()
    await session.refresh(boiler)
    return boiler


async def rename_boiler(session: AsyncSession, boiler: Boiler, raw_name: str) -> None:
    code = _clean(raw_name)
    taken = await session.scalar(select(Boiler.id).where(Boiler.code == code))
    if taken is not None and taken != boiler.id:
        raise RegistryError(RegistryError.DUPLICATE)
    boiler.code = code
    await session.commit()


async def boiler_loads_count(session: AsyncSession, boiler_id: int) -> int:
    stmt = select(func.count(Load.id)).where(Load.boiler_id == boiler_id)
    return int(await session.scalar(stmt) or 0)


async def delete_boiler(session: AsyncSession, boiler: Boiler) -> bool:
    """Remove a boiler. Returns True if it was archived instead of deleted.

    A boiler that already has loads is only archived (hidden from input and
    menus) so that past reports keep their data. Its norms are dropped and its
    houses are unlinked in both cases.
    """
    has_loads = await boiler_loads_count(session, boiler.id) > 0
    await session.execute(delete(LoadNorm).where(LoadNorm.boiler_id == boiler.id))
    await session.execute(update(House).where(House.boiler_id == boiler.id).values(boiler_id=None))
    await schedule.clear_bookings(session, boiler.id)
    await session.execute(
        update(Boiler).where(Boiler.tended_with_id == boiler.id).values(tended_with_id=None)
    )
    boiler.tended_with_id = None
    if has_loads:
        boiler.is_active = False
    else:
        await session.delete(boiler)
    await session.commit()
    return has_loads


# --- houses ------------------------------------------------------------------
async def list_houses(session: AsyncSession) -> list[House]:
    return list((await session.scalars(select(House).order_by(House.id))).all())


async def get_house(session: AsyncSession, house_id: int) -> House | None:
    return await session.get(House, house_id)


async def create_house(session: AsyncSession, raw_name: str) -> House:
    code = _clean(raw_name)
    if await session.scalar(select(House.id).where(House.code == code)) is not None:
        raise RegistryError(RegistryError.DUPLICATE)
    house = House(code=code)
    session.add(house)
    await session.commit()
    await session.refresh(house)
    return house


async def rename_house(session: AsyncSession, house: House, raw_name: str) -> None:
    code = _clean(raw_name)
    taken = await session.scalar(select(House.id).where(House.code == code))
    if taken is not None and taken != house.id:
        raise RegistryError(RegistryError.DUPLICATE)
    house.code = code
    await session.commit()


async def set_house_boiler(session: AsyncSession, house: House, boiler_id: int | None) -> None:
    house.boiler_id = boiler_id
    await session.commit()
    await session.refresh(house)


async def house_premises_count(session: AsyncSession, house_id: int) -> int:
    stmt = select(func.count(Premise.id)).where(Premise.house_id == house_id)
    return int(await session.scalar(stmt) or 0)


async def delete_house(session: AsyncSession, house: House) -> None:
    """Delete a house together with its premises."""
    await session.execute(delete(Premise).where(Premise.house_id == house.id))
    await session.delete(house)
    await session.commit()
