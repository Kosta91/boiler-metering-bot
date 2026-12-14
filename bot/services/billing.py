"""Briquette purchase price and fuel cost."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import BriquettePrice

CENT = Decimal("0.01")


def fuel_cost(total_kg: Decimal, price_per_ton: Decimal) -> Decimal:
    return (total_kg / Decimal(1000) * price_per_ton).quantize(CENT, ROUND_HALF_UP)


async def current_price(session: AsyncSession) -> BriquettePrice | None:
    """The latest price entered; history is kept for audit."""
    stmt = select(BriquettePrice).order_by(BriquettePrice.id.desc()).limit(1)
    return await session.scalar(stmt)


async def set_price(
    session: AsyncSession, price_per_ton: Decimal, user_id: int, today: date
) -> BriquettePrice:
    price = BriquettePrice(price_per_ton=price_per_ton, valid_from=today, set_by=user_id)
    session.add(price)
    await session.commit()
    return price
