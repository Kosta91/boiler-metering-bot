"""Consumption aggregates."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Boiler, Load
from ..periods import Period


@dataclass(frozen=True)
class BoilerTotal:
    boiler: Boiler
    kg: Decimal
    count: int
    avg_temp: Decimal | None


@dataclass(frozen=True)
class DailyTotal:
    day: date
    boiler_id: int
    kg: Decimal
    count: int
    avg_temp: Decimal | None


def _in_period(period: Period):
    return and_(
        Load.is_deleted.is_(False),
        Load.loaded_at >= period.start,
        Load.loaded_at < period.end,
    )


async def boiler_totals(
    session: AsyncSession, period: Period, boiler_id: int | None = None
) -> list[BoilerTotal]:
    """Totals per boiler; active boilers without loads are returned with zeroes.

    An archived boiler is listed only if it has loads in the period.
    """
    boilers = (await session.scalars(select(Boiler).order_by(Boiler.id))).all()
    stmt = (
        select(Load.boiler_id, func.sum(Load.kg), func.count(Load.id), func.avg(Load.temp_c))
        .where(_in_period(period))
        .group_by(Load.boiler_id)
    )
    rows = {r[0]: r for r in (await session.execute(stmt)).all()}
    result = []
    for boiler in boilers:
        if boiler_id is not None and boiler.id != boiler_id:
            continue
        row = rows.get(boiler.id)
        if row is None and not boiler.is_active:
            continue
        result.append(
            BoilerTotal(
                boiler=boiler,
                kg=row[1] if row else Decimal(0),
                count=row[2] if row else 0,
                avg_temp=row[3] if row else None,
            )
        )
    return result


async def daily_totals(
    session: AsyncSession, period: Period, tz_name: str, boiler_id: int | None = None
) -> list[DailyTotal]:
    day = func.date(func.timezone(tz_name, Load.loaded_at)).label("day")
    stmt = (
        select(day, Load.boiler_id, func.sum(Load.kg), func.count(Load.id), func.avg(Load.temp_c))
        .where(_in_period(period))
        .group_by(day, Load.boiler_id)
        .order_by(day, Load.boiler_id)
    )
    if boiler_id is not None:
        stmt = stmt.where(Load.boiler_id == boiler_id)
    return [DailyTotal(*row) for row in (await session.execute(stmt)).all()]


async def loads_in_period(
    session: AsyncSession, period: Period, boiler_id: int | None = None
) -> list[Load]:
    stmt = select(Load).where(_in_period(period)).order_by(Load.loaded_at, Load.id)
    if boiler_id is not None:
        stmt = stmt.where(Load.boiler_id == boiler_id)
    return list((await session.scalars(stmt)).all())
