"""Recommended load table: temperature range -> kg range, per boiler.

While the table is empty for a boiler, no check is performed. When a matching
row exists and the entered weight falls outside it, the stoker is asked to
confirm the value.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import LoadNorm

OPEN_BOUND_MARKS = ("*", "...")
_NEG_INF = Decimal("-Infinity")
_POS_INF = Decimal("Infinity")


class NormError(ValueError):
    FORMAT = "format"
    RANGE = "range"
    OVERLAP = "overlap"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _bounds(temp_from: Decimal | None, temp_to: Decimal | None) -> tuple[Decimal, Decimal]:
    return (
        _NEG_INF if temp_from is None else temp_from,
        _POS_INF if temp_to is None else temp_to,
    )


def matches(norm: LoadNorm, temp: Decimal) -> bool:
    low, high = _bounds(norm.temp_from, norm.temp_to)
    return low <= temp < high


def within(norm: LoadNorm, kg: Decimal) -> bool:
    return norm.kg_min <= kg <= norm.kg_max


def parse_row(text: str) -> tuple[Decimal | None, Decimal | None, Decimal, Decimal]:
    """Parse "<temp_from> <temp_to> <kg_min> <kg_max>"; "*" is an open bound."""
    parts = text.replace(";", " ").replace(",", ".").replace("−", "-").split()
    if len(parts) != 4:
        raise NormError(NormError.FORMAT)
    try:
        temp_from = None if parts[0] in OPEN_BOUND_MARKS else Decimal(parts[0])
        temp_to = None if parts[1] in OPEN_BOUND_MARKS else Decimal(parts[1])
        kg_min, kg_max = Decimal(parts[2]), Decimal(parts[3])
    except InvalidOperation:
        raise NormError(NormError.FORMAT) from None
    values = [v for v in (temp_from, temp_to, kg_min, kg_max) if v is not None]
    if not all(v.is_finite() and abs(v) < 1000 for v in values):
        raise NormError(NormError.FORMAT)
    low, high = _bounds(temp_from, temp_to)
    if low >= high or kg_min < 0 or kg_min > kg_max:
        raise NormError(NormError.RANGE)
    tenth = Decimal("0.1")
    return (
        None if temp_from is None else temp_from.quantize(tenth),
        None if temp_to is None else temp_to.quantize(tenth),
        kg_min.quantize(tenth),
        kg_max.quantize(tenth),
    )


async def list_for_boiler(session: AsyncSession, boiler_id: int) -> list[LoadNorm]:
    rows = (
        await session.scalars(select(LoadNorm).where(LoadNorm.boiler_id == boiler_id))
    ).all()
    return sorted(rows, key=lambda n: _bounds(n.temp_from, n.temp_to))


async def find(session: AsyncSession, boiler_id: int, temp: float | None) -> LoadNorm | None:
    """Return the row covering the temperature, or None (no check)."""
    if temp is None:
        return None
    value = Decimal(str(round(temp, 1)))
    for norm in await list_for_boiler(session, boiler_id):
        if matches(norm, value):
            return norm
    return None


async def add(
    session: AsyncSession,
    boiler_id: int,
    temp_from: Decimal | None,
    temp_to: Decimal | None,
    kg_min: Decimal,
    kg_max: Decimal,
) -> LoadNorm:
    low, high = _bounds(temp_from, temp_to)
    for other in await list_for_boiler(session, boiler_id):
        other_low, other_high = _bounds(other.temp_from, other.temp_to)
        if low < other_high and other_low < high:
            raise NormError(NormError.OVERLAP)
    norm = LoadNorm(
        boiler_id=boiler_id, temp_from=temp_from, temp_to=temp_to, kg_min=kg_min, kg_max=kg_max
    )
    session.add(norm)
    await session.commit()
    return norm


async def get(session: AsyncSession, norm_id: int) -> LoadNorm | None:
    return await session.get(LoadNorm, norm_id)


async def delete(session: AsyncSession, norm: LoadNorm) -> None:
    await session.delete(norm)
    await session.commit()
