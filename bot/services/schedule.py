"""Stoking schedule: who tends which boilers at 00:00, 06:00, 12:00 and 18:00.

Boilers that are tended in one go form a group (a column of the schedule): the
group is identified by its leading boiler, the others refer to it through
Boiler.tended_with_id. A slot is an aware datetime in the bot's time zone.

A slot is taken by a one-off booking or, if there is none, by the daily booking
for its hour. A one-off row without a user means "free on this day" and hides
the daily one. Bookings of people who are no longer stokers do not count.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AppSetting, Boiler, Role, ShiftBooking, ShiftDaily, User
from . import app_settings

SLOT_HOURS = (0, 6, 12, 18)
SLOTS_SHOWN = 8
# Hours without a "nobody has taken it" warning until the admin switches it on:
# 05:45 is no time to wake everybody
QUIET_HOURS = frozenset({6})
STOKER_ROLES = (Role.STOKER.value, Role.ADMIN.value)


class ScheduleChanged(Exception):
    """The slot is no longer in the state the person has seen."""


@dataclass(frozen=True)
class Group:
    """Boilers tended together; id is the id of the leading boiler."""

    id: int
    boilers: tuple[Boiler, ...]


@dataclass(frozen=True)
class Holding:
    """Who has a slot now (None = free) and who has its hour every day."""

    user: User | None = None
    daily_user: User | None = None

    @property
    def is_daily(self) -> bool:
        return self.user is not None and self.daily_user is not None and self.user.id == self.daily_user.id


# --- slots -------------------------------------------------------------------
def next_slots(now: datetime, tz: ZoneInfo, count: int = SLOTS_SHOWN) -> list[datetime]:
    """The nearest slots that have not started yet."""
    day = now.astimezone(tz).date()
    slots: list[datetime] = []
    while len(slots) < count:
        for hour in SLOT_HOURS:
            slot = datetime.combine(day, time(hour), tz)
            if slot > now and len(slots) < count:
                slots.append(slot)
        day += timedelta(days=1)
    return slots


def slot_key(slot: datetime) -> str:
    """Compact form for callback data: local YYYYMMDDHH."""
    return slot.strftime("%Y%m%d%H")


def parse_slot(key: str, tz: ZoneInfo) -> datetime:
    return datetime.strptime(key, "%Y%m%d%H").replace(tzinfo=tz)


# --- groups of boilers -------------------------------------------------------
async def list_groups(session: AsyncSession) -> list[Group]:
    boilers = (
        await session.scalars(select(Boiler).where(Boiler.is_active.is_(True)).order_by(Boiler.id))
    ).all()
    return [
        Group(lead.id, (lead, *(b for b in boilers if b.tended_with_id == lead.id)))
        for lead in boilers
        if lead.tended_with_id is None
    ]


async def set_tended_with(session: AsyncSession, boiler: Boiler, lead_id: int | None) -> None:
    """Put a boiler into the group of another one, or (None) into its own.

    The bookings of a group that ceases to exist are dropped; boilers that
    were tended with this one move along.
    """
    if lead_id is not None:
        await clear_bookings(session, boiler.id)
        await session.execute(
            update(Boiler).where(Boiler.tended_with_id == boiler.id).values(tended_with_id=lead_id)
        )
    boiler.tended_with_id = lead_id
    await session.commit()


async def clear_bookings(session: AsyncSession, group_id: int) -> None:
    """Delete all bookings of a group (without a commit)."""
    for model in (ShiftBooking, ShiftDaily):
        await session.execute(delete(model).where(model.boiler_id == group_id))


# --- reading -----------------------------------------------------------------
def _works(user: User | None) -> User | None:
    return user if user is not None and user.is_active and user.role in STOKER_ROLES else None


async def holdings(
    session: AsyncSession, group_ids: list[int], slots: list[datetime]
) -> dict[tuple[int, datetime], Holding]:
    fresh = {"populate_existing": True}
    once = {
        (row.boiler_id, row.slot_at.astimezone(timezone.utc)): row.user
        for row in (
            await session.scalars(
                select(ShiftBooking).where(
                    ShiftBooking.boiler_id.in_(group_ids), ShiftBooking.slot_at.in_(slots)
                ),
                execution_options=fresh,
            )
        ).all()
    }
    daily = {
        (row.boiler_id, row.hour): _works(row.user)
        for row in (
            await session.scalars(
                select(ShiftDaily).where(ShiftDaily.boiler_id.in_(group_ids)), execution_options=fresh
            )
        ).all()
    }
    result = {}
    for group_id in group_ids:
        for slot in slots:
            every_day = daily.get((group_id, slot.hour))
            key = (group_id, slot.astimezone(timezone.utc))
            user = _works(once[key]) if key in once else every_day
            result[(group_id, slot)] = Holding(user, every_day)
    return result


async def holding(session: AsyncSession, group_id: int, slot: datetime) -> Holding:
    return (await holdings(session, [group_id], [slot]))[(group_id, slot)]


async def stokers(session: AsyncSession) -> list[User]:
    """Everybody who takes part in the schedule and can be written to."""
    stmt = select(User).where(
        User.is_active.is_(True), User.role.in_(STOKER_ROLES), User.tg_id.is_not(None)
    )
    return list((await session.scalars(stmt.order_by(User.id))).all())


# --- switches of the free slot warnings --------------------------------------
def _alert_key(group_id: int, hour: int) -> str:
    return f"slot_alert:{group_id}:{hour}"


async def alert_switches(
    session: AsyncSession, group_ids: list[int]
) -> dict[tuple[int, int], bool]:
    """Whether a free slot is warned about, per group and hour."""
    keys = {_alert_key(g, hour): (g, hour) for g in group_ids for hour in SLOT_HOURS}
    rows = await session.scalars(
        select(AppSetting).where(AppSetting.key.in_(keys)),
        execution_options={"populate_existing": True},
    )
    stored = {keys[row.key]: row.value == "1" for row in rows}
    return {at: stored.get(at, at[1] not in QUIET_HOURS) for at in keys.values()}


async def toggle_alert(session: AsyncSession, group_id: int, hour: int) -> None:
    switches = await alert_switches(session, [group_id])
    await app_settings.set_bool(
        session, _alert_key(group_id, hour), not switches[(group_id, hour)]
    )


# --- changing ----------------------------------------------------------------
async def _locked(session: AsyncSession, group_id: int, slot: datetime) -> Holding:
    """Serialize changes of one group, so that of two simultaneous taps one wins."""
    await session.execute(select(Boiler.id).where(Boiler.id == group_id).with_for_update())
    return await holding(session, group_id, slot)


async def _write(session: AsyncSession, group_id: int, slot: datetime, user_id: int | None) -> None:
    await _forget(session, group_id, slot)
    session.add(ShiftBooking(boiler_id=group_id, slot_at=slot, user_id=user_id))


async def _forget(session: AsyncSession, group_id: int, slot: datetime) -> None:
    await session.execute(
        delete(ShiftBooking).where(ShiftBooking.boiler_id == group_id, ShiftBooking.slot_at == slot)
    )


def _same(user: User | None, user_id: int | None) -> bool:
    return (user.id if user is not None else None) == user_id


async def take(
    session: AsyncSession, group_id: int, slot: datetime, user: User, seen_holder_id: int | None
) -> User | None:
    """Give the slot of this day to the user; returns the person it was taken from.

    seen_holder_id is the holder the user agreed to replace (None = free slot).
    """
    current = await _locked(session, group_id, slot)
    if not _same(current.user, seen_holder_id):
        await session.commit()  # nothing changed: just release the lock
        raise ScheduleChanged
    if current.daily_user is not None and current.daily_user.id == user.id:
        await _forget(session, group_id, slot)  # back to the user's own daily booking
    else:
        await _write(session, group_id, slot, user.id)
    await session.commit()
    return current.user


async def release(session: AsyncSession, group_id: int, slot: datetime, user: User) -> None:
    """Free the user's slot on this day; daily bookings of the hour stay."""
    current = await _locked(session, group_id, slot)
    if not _same(current.user, user.id):
        await session.commit()  # nothing changed: just release the lock
        raise ScheduleChanged
    if current.daily_user is not None:
        await _write(session, group_id, slot, None)
    else:
        await _forget(session, group_id, slot)
    await session.commit()


async def take_daily(
    session: AsyncSession, group_id: int, slot: datetime, user: User, seen_holder_id: int | None
) -> User | None:
    """Make the hour of the user's slot theirs every day; returns the replaced person."""
    current = await _locked(session, group_id, slot)
    if not _same(current.user, user.id) or not _same(current.daily_user, seen_holder_id):
        await session.commit()  # nothing changed: just release the lock
        raise ScheduleChanged
    await session.execute(
        delete(ShiftDaily).where(ShiftDaily.boiler_id == group_id, ShiftDaily.hour == slot.hour)
    )
    session.add(ShiftDaily(boiler_id=group_id, hour=slot.hour, user_id=user.id))
    await _forget(session, group_id, slot)
    await session.commit()
    return current.daily_user


async def drop_daily(
    session: AsyncSession, group_id: int, slot: datetime, holder_id: int
) -> User:
    """Cancel the daily booking of the hour; one-off bookings stay."""
    current = await _locked(session, group_id, slot)
    if current.daily_user is None or current.daily_user.id != holder_id:
        await session.commit()  # nothing changed: just release the lock
        raise ScheduleChanged
    await session.execute(
        delete(ShiftDaily).where(ShiftDaily.boiler_id == group_id, ShiftDaily.hour == slot.hour)
    )
    await session.commit()
    return current.daily_user


async def forget_past(session: AsyncSession, before: datetime) -> None:
    await session.execute(delete(ShiftBooking).where(ShiftBooking.slot_at < before))
    await session.commit()
