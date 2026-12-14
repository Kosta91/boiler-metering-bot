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
) -> list[tuple[list[tuple[Decimal, Decimal]], Decimal]]:
    """Which batches each load is taken from when loads consume them FIFO.

    Loads are given in chronological order. For each one the result holds its
    parts as (price per tonne, kg) — a load may straddle two batches — and the
    kilograms left without a price: the part burnt beyond every delivery
    entered so far, which gets a price when the next delivery arrives.
    """
    result = []
    index = 0
    left = batches[0][1] * KG_PER_TONNE if batches else Decimal(0)
    for kg in loads_kg:
        need = kg
        parts: list[tuple[Decimal, Decimal]] = []
        while need > 0 and index < len(batches):
            if left <= 0:
                index += 1
                if index < len(batches):
                    left = batches[index][1] * KG_PER_TONNE
                continue
            used = min(need, left)
            parts.append((batches[index][0], used))
            need -= used
            left -= used
        result.append((parts, need))
    return result


def share_out(total: Decimal, weights: dict[int, Decimal]) -> dict[int, Decimal]:
    """Split an amount in proportion to the weights, to the cent, without losing any.

    The rounding remainder goes to the largest share.
    """
    whole = sum(weights.values(), Decimal(0))
    if whole <= 0:
        return dict.fromkeys(weights, Decimal(0))
    shares = {
        key: (total * weight / whole).quantize(_CENT, ROUND_HALF_UP)
        for key, weight in weights.items()
    }
    largest = max(shares, key=lambda key: (weights[key], -key))
    shares[largest] += total - sum(shares.values(), Decimal(0))
    return shares


@dataclass(frozen=True)
class PeriodCost:
    """What the fuel burnt in a period cost, by the stock deliveries it came from."""

    # (price per tonne, kg burnt at that price), in the order the batches were used
    by_price: list[tuple[Decimal, Decimal]]
    # Kilograms no delivery covers (burnt before the stock was tracked or
    # beyond everything delivered): no price
    unpriced_kg: Decimal
    total: Decimal
    # Boiler id -> its share of the total. All boilers draw from one store, so
    # the cost is spread by kilograms burnt: every boiler pays the same
    # average price, whichever batch its loads happened to fall on.
    by_boiler: dict[int, Decimal]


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


async def period_costs(session: AsyncSession, start: datetime, end: datetime) -> PeriodCost | None:
    """FIFO cost of the loads made in [start, end).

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

    by_price: dict[Decimal, Decimal] = {}  # insertion order = order of use
    unpriced = Decimal(0)
    burnt: dict[int, Decimal] = {}
    for load, (parts, load_unpriced) in zip(queue, priced):
        if load.loaded_at < start:
            continue
        for price, kg in parts:
            by_price[price] = by_price.get(price, Decimal(0)) + kg
        unpriced += load_unpriced
        burnt[load.boiler_id] = burnt.get(load.boiler_id, Decimal(0)) + load.kg
    # Loads of the period made before the stock started to be tracked
    for load in loads:
        if start <= load.loaded_at < tracked_from:
            unpriced += load.kg
            burnt[load.boiler_id] = burnt.get(load.boiler_id, Decimal(0)) + load.kg

    total = sum(
        (kg / KG_PER_TONNE * price for price, kg in by_price.items()), Decimal(0)
    ).quantize(_CENT, ROUND_HALF_UP)
    return PeriodCost(
        by_price=list(by_price.items()),
        unpriced_kg=unpriced,
        total=total,
        by_boiler=share_out(total, burnt),
    )
