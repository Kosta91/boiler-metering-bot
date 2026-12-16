"""Background warning: the next stoking slot is close and nobody has taken it."""

from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from . import keyboards as kb
from . import texts
from .models import User
from .services import app_settings, schedule

log = logging.getLogger(__name__)

WARN_BEFORE = timedelta(minutes=15)
CHECK_INTERVAL = 20  # seconds
KEEP_PAST = timedelta(days=7)


async def send(bot: Bot, user: User, text: str, markup=None) -> bool:
    """Write to a person first; False if they cannot be reached (bot blocked etc.)."""
    if user.tg_id is None:
        return False
    try:
        await bot.send_message(user.tg_id, text, reply_markup=markup)
    except TelegramAPIError as error:
        log.warning("Could not write to user %s: %s", user.id, error)
        return False
    return True


async def warn_free_slots(
    bot: Bot, sessionmaker: async_sessionmaker[AsyncSession], tz: ZoneInfo, now: datetime
) -> None:
    """Warn all stokers once about each group whose next slot is free.

    What has been warned about is stored, so a restart does not repeat it. A
    slot given up within the last minutes is noticed on the next check. Groups
    and hours the administrator has switched off are skipped.
    """
    slot = schedule.next_slots(now, tz, 1)[0]
    if slot - now > WARN_BEFORE:
        return
    async with sessionmaker() as session:
        groups = await schedule.list_groups(session)
        switches = await schedule.alert_switches(session, [g.id for g in groups])
        groups = [g for g in groups if switches[(g.id, slot.hour)]]
        found = await schedule.holdings(session, [g.id for g in groups], [slot])
        key = schedule.slot_key(slot)
        stored_key, _, stored_ids = (
            await app_settings.get_text(session, app_settings.SLOTS_WARNED) or ""
        ).partition(":")
        warned = set(stored_ids.split(",")) - {""} if stored_key == key else set()
        free = [g for g in groups if found[(g.id, slot)].user is None and str(g.id) not in warned]
        if not free:
            return
        warned |= {str(g.id) for g in free}
        # Stored before sending: better a lost warning than a repeated one
        await app_settings.set_text(
            session, app_settings.SLOTS_WARNED, f"{key}:{','.join(sorted(warned))}"
        )
        people = await schedule.stokers(session)
        await schedule.forget_past(session, now - KEEP_PAST)
    minutes = math.ceil((slot - now).total_seconds() / 60)
    for person in people:
        await send(bot, person, texts.slot_free_warning(slot, free, minutes), kb.schedule_free(free, slot))


async def watch_free_slots(
    bot: Bot, sessionmaker: async_sessionmaker[AsyncSession], tz: ZoneInfo
) -> None:
    while True:
        try:
            await warn_free_slots(bot, sessionmaker, tz, datetime.now(timezone.utc))
        except Exception:  # noqa: BLE001 - the watch must survive any single failure
            log.exception("Check of free slots failed")
        await asyncio.sleep(CHECK_INTERVAL)
