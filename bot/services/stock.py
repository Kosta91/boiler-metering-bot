"""Briquette stock: deliveries entered by the accountant and what is left of them.

A delivery is a batch: tonnes at a price per tonne. Loads recorded by stokers
consume the stock first-in-first-out, oldest batch first. Only loads made
since the first delivery was entered count: whatever was burnt before the
stock started to be tracked has nothing to be subtracted from.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Load, StockDelivery

KG_PER_TONNE = Decimal(1000)
MAX_TONNES = Decimal(10000)
MAX_PRICE = Decimal(10_000_000)
_GRAM = Decimal("0.001")
_CENT = Decimal("0.01")


class StockError(ValueError):
    TONNES = "tonnes"
    PRICE = "price"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class StockSummary:
    # (price per tonne, tonnes left) in ascending price order; empty groups omitted
    groups: list[tuple[Decimal, Decimal]]
    total_tonnes: Decimal
    # Weighted average price of what is left; None when the stock is empty
    average_price: Decimal | None
    # Tonnes burnt beyond everything delivered (deliveries not entered yet)
    shortage_tonnes: Decimal
    # False until the first delivery has been entered
    tracked: bool


def _number(raw: str) -> Decimal | None:
    try:
        value = Decimal(raw.strip().replace(" ", "").replace(" ", "").replace(",", "."))
    except ArithmeticError:
        return None
    return value if value.is_finite() else None


def parse_tonnes(raw: str) -> Decimal:
    value = _number(raw)
    if value is None or value <= 0 or value > MAX_TONNES:
        raise StockError(StockError.TONNES)
    value = value.quantize(_GRAM, ROUND_HALF_UP)
    if value <= 0:
        raise StockError(StockError.TONNES)
    return value


def parse_price(raw: str) -> Decimal:
    value = _number(raw)
    if value is None or value <= 0 or value >= MAX_PRICE:
        raise StockError(StockError.PRICE)
    value = value.quantize(_CENT, ROUND_HALF_UP)
    if value <= 0:
        raise StockError(StockError.PRICE)
    return value


def fifo(
    batches: list[tuple[Decimal, Decimal]], consumed_kg: Decimal
) -> tuple[list[tuple[Decimal, Decimal]], Decimal]:
    """Consume kilograms from (price, tonnes) batches, oldest first.

    Returns the batches with what is left of each (in tonnes) and the tonnes
    consumed beyond the whole stock.
    """
    to_consume = consumed_kg / KG_PER_TONNE
    left = []
    for price, tonnes in batches:
        used = min(tonnes, to_consume)
        to_consume -= used
        left.append((price, tonnes - used))
    return left, to_consume


def price_loads(
    batches: list[tuple[Decimal, Decimal]], loads_kg: list[Decimal]
) -> list[tuple[Decimal, Decimal]]:
    """Cost of each load when loads, in chronological order, consume batches FIFO.

    Returns (cost, unpriced_kg) per load. A load may straddle two batches and
    is then priced partly by each. unpriced_kg is the part burnt beyond every
    delivery entered so far: it has no price until the next delivery arrives.
    """
    result = []
    index = 0
    left = batches[0][1] * KG_PER_TONNE if batches else Decimal(0)
    for kg in loads_kg:
        need, cost = kg, Decimal(0)
        while need > 0 and index < len(batches):
            if left <= 0:
                index += 1
                if index < len(batches):
                    left = batches[index][1] * KG_PER_TONNE
                continue
            used = min(need, left)
            cost += used / KG_PER_TONNE * batches[index][0]
            need -= used
            left -= used
        result.append((cost, need))
    return result


@dataclass(frozen=True)
class BoilerCost:
    # Cost of the fuel burnt in the period, by the prices of the batches it came from
    cost: Decimal
    # Kilograms that could not be priced (burnt before the stock was tracked or
    # beyond everything delivered)
    unpriced_kg: Decimal


def summarize(batches: list[tuple[Decimal, Decimal]], consumed_kg: Decimal) -> StockSummary:
    left, shortage = fifo(batches, consumed_kg)
    by_price: dict[Decimal, Decimal] = {}
    for price, tonnes in left:
        if tonnes > 0:
            by_price[price] = by_price.get(price, Decimal(0)) + tonnes
    total = sum(by_price.values(), Decimal(0))
    average = None
    if total > 0:
        value = sum((price * tonnes for price, tonnes in by_price.items()), Decimal(0))
        average = (value / total).quantize(_CENT, ROUND_HALF_UP)
    return StockSummary(
        groups=sorted(by_price.items()),
        total_tonnes=total,
        average_price=average,
        shortage_tonnes=shortage,
        tracked=bool(batches),
    )


async def summary(session: AsyncSession) -> StockSummary:
    deliveries = (
        await session.scalars(
            select(StockDelivery)
            .where(StockDelivery.is_deleted.is_(False))
            .order_by(StockDelivery.created_at, StockDelivery.id)
        )
    ).all()
    if not deliveries:
        return summarize([], Decimal(0))
    consumed = await session.scalar(
        select(func.coalesce(func.sum(Load.kg), 0)).where(
            Load.is_deleted.is_(False), Load.loaded_at >= deliveries[0].created_at
        )
    )
    return summarize([(d.price_per_ton, d.tonnes) for d in deliveries], Decimal(consumed))


async def add_delivery(
    session: AsyncSession, tonnes: Decimal, price_per_ton: Decimal, user_id: int
) -> StockDelivery:
    delivery = StockDelivery(tonnes=tonnes, price_per_ton=price_per_ton, user_id=user_id)
    session.add(delivery)
    await session.commit()
    await session.refresh(delivery)
    return delivery


async def get_delivery(session: AsyncSession, delivery_id: int) -> StockDelivery | None:
    return await session.get(StockDelivery, delivery_id)


async def journal(session: AsyncSession, limit: int = 20) -> list[StockDelivery]:
    """Latest deliveries, newest first, including the cancelled ones."""
    stmt = (
        select(StockDelivery)
        .order_by(StockDelivery.created_at.desc(), StockDelivery.id.desc())
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())


async def cancel_delivery(session: AsyncSession, delivery: StockDelivery, user_id: int) -> None:
    """Take a delivery out of the stock; the journal keeps it, marked as cancelled."""
    delivery.is_deleted = True
    delivery.deleted_by = user_id
    delivery.deleted_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(delivery)


async def period_costs(
    session: AsyncSession, start: datetime, end: datetime
) -> dict[int, BoilerCost] | None:
    """FIFO cost of the loads made in [start, end), per boiler id.

    Returns None while no delivery has been entered (nothing to price with).
    Every load since the first delivery is walked in chronological order, so a
    load in the period is priced by the batch its place in the queue falls on.
    """
    deliveries = (
        await session.scalars(
            select(StockDelivery)
            .where(StockDelivery.is_deleted.is_(False))
            .order_by(StockDelivery.created_at, StockDelivery.id)
        )
    ).all()
    if not deliveries:
        return None
    tracked_from = deliveries[0].created_at
    loads = (
        await session.scalars(
            select(Load)
            .where(Load.is_deleted.is_(False), Load.loaded_at < end)
            .order_by(Load.loaded_at, Load.id)
        )
    ).all()
    queue = [load for load in loads if load.loaded_at >= tracked_from]
    priced = price_loads(
        [(d.price_per_ton, d.tonnes) for d in deliveries], [load.kg for load in queue]
    )

    cost: dict[int, Decimal] = {}
    unpriced: dict[int, Decimal] = {}
    for load, (load_cost, load_unpriced) in zip(queue, priced):
        if load.loaded_at >= start:
            cost[load.boiler_id] = cost.get(load.boiler_id, Decimal(0)) + load_cost
            unpriced[load.boiler_id] = unpriced.get(load.boiler_id, Decimal(0)) + load_unpriced
    # Loads of the period made before the stock started to be tracked
    for load in loads:
        if start <= load.loaded_at < tracked_from:
            unpriced[load.boiler_id] = unpriced.get(load.boiler_id, Decimal(0)) + load.kg
    return {
        boiler_id: BoilerCost(
            cost=cost.get(boiler_id, Decimal(0)).quantize(_CENT, ROUND_HALF_UP),
            unpriced_kg=unpriced.get(boiler_id, Decimal(0)),
        )
        for boiler_id in set(cost) | set(unpriced)
    }
