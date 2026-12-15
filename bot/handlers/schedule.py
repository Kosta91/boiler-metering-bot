"""Stoking schedule: stokers (and admins) book the time they tend the boilers."""

from __future__ import annotations

from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from .. import keyboards as kb
from .. import texts
from ..alerts import send
from ..config import Settings
from ..filters import RoleFilter
from ..models import Role, User
from ..services import schedule
from ..services.schedule import Group, ScheduleChanged

router = Router(name="schedule")
router.message.filter(RoleFilter(Role.STOKER))
router.callback_query.filter(RoleFilter(Role.STOKER))


async def _edit(callback: CallbackQuery, text: str, markup) -> None:
    try:
        await callback.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as error:
        # The screen already shows exactly this (e.g. a double tap)
        if "not modified" not in str(error):
            raise


async def _grid(session: AsyncSession, settings: Settings):
    groups = await schedule.list_groups(session)
    if not groups:
        return texts.NO_BOILERS, None
    slots = schedule.next_slots(datetime.now(timezone.utc), settings.tz)
    found = await schedule.holdings(session, [g.id for g in groups], slots)
    return texts.schedule(groups, slots, found), kb.schedule_grid(groups, slots, found)


async def _show_grid(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
    notice: str | None = None,
    alert: bool = False,
) -> None:
    await _edit(callback, *await _grid(session, settings))
    await callback.answer(notice, show_alert=alert)


async def _target(
    callback: CallbackQuery, session: AsyncSession, settings: Settings
) -> tuple[Group, datetime, list[Group]] | None:
    """Group and slot of "gr:<action>:<group>:<slot>[...]"; None if out of date."""
    _, _, group_id, key, *_ = callback.data.split(":")
    groups = await schedule.list_groups(session)
    group = next((g for g in groups if g.id == int(group_id)), None)
    slot = schedule.parse_slot(key, settings.tz)
    if group is None or slot <= datetime.now(timezone.utc):
        await _show_grid(callback, session, settings, texts.SLOT_PAST, alert=True)
        return None
    return group, slot, groups


def _expected(callback: CallbackQuery) -> int | None:
    """The trailing id in callback data: the holder the person has seen (0 = nobody)."""
    return int(callback.data.split(":")[4]) or None


@router.message(F.text == texts.BTN_SCHEDULE)
async def menu_schedule(
    message: Message, state: FSMContext, session: AsyncSession, settings: Settings
) -> None:
    await state.clear()
    text, markup = await _grid(session, settings)
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data == "gr:title")
async def column_title(callback: CallbackQuery) -> None:
    """Column headers are buttons only because Telegram has no other table cells."""
    await callback.answer()


@router.callback_query(F.data == "gr:grid")
async def back_to_grid(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    await _show_grid(callback, session, settings)


@router.callback_query(F.data.startswith("gr:s:"))
async def slot_tapped(
    callback: CallbackQuery, session: AsyncSession, settings: Settings, user: User
) -> None:
    """A free slot is booked at once; a taken one opens its card."""
    target = await _target(callback, session, settings)
    if target is None:
        return
    group, slot, groups = target
    current = await schedule.holding(session, group.id, slot)
    if current.user is None:
        try:
            await schedule.take(session, group.id, slot, user, None)
        except ScheduleChanged:
            await _show_grid(callback, session, settings, texts.SLOT_CHANGED, alert=True)
            return
        await _show_grid(callback, session, settings, texts.slot_booked(group, slot))
        return
    if current.user.id == user.id:
        others = [g for g in groups if g.id != group.id]
        taken = await schedule.holdings(session, [g.id for g in others], [slot])
        others = [g for g in others if getattr(taken[(g.id, slot)].user, "id", None) != user.id]
        markup = kb.schedule_own(group, slot, current, others)
    else:
        markup = kb.schedule_foreign(group, slot, current, user.role == Role.ADMIN.value)
    await _edit(callback, texts.slot_card(group, slot, current, user), markup)
    await callback.answer()


async def _done(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
    bot: Bot,
    replaced: User | None,
    message: str,
    notice: str,
) -> None:
    """Show the grid after a change and tell the person who lost the time."""
    reached = replaced is None or await send(bot, replaced, message)
    if reached:
        await _show_grid(callback, session, settings, notice)
    else:
        await _show_grid(callback, session, settings, texts.not_notified(replaced), alert=True)


@router.callback_query(F.data.startswith("gr:take:"))
async def slot_taken_over(
    callback: CallbackQuery, session: AsyncSession, settings: Settings, user: User, bot: Bot
) -> None:
    target = await _target(callback, session, settings)
    if target is None:
        return
    group, slot, _ = target
    before = await schedule.holding(session, group.id, slot)
    try:
        replaced = await schedule.take(session, group.id, slot, user, _expected(callback))
    except ScheduleChanged:
        await _show_grid(callback, session, settings, texts.SLOT_CHANGED, alert=True)
        return
    await _done(
        callback, session, settings, bot, replaced,
        texts.slot_lost(group, slot, user, before.is_daily), texts.slot_booked(group, slot),
    )


@router.callback_query(F.data.startswith("gr:free:"))
async def slot_released(
    callback: CallbackQuery, session: AsyncSession, settings: Settings, user: User
) -> None:
    target = await _target(callback, session, settings)
    if target is None:
        return
    group, slot, _ = target
    try:
        await schedule.release(session, group.id, slot, user)
    except ScheduleChanged:
        await _show_grid(callback, session, settings, texts.SLOT_CHANGED, alert=True)
        return
    await _show_grid(callback, session, settings, texts.slot_freed(group, slot))


@router.callback_query(F.data.startswith("gr:day:"))
async def daily_asked(
    callback: CallbackQuery, session: AsyncSession, settings: Settings, user: User, bot: Bot
) -> None:
    """Book the hour for every day; somebody else's daily booking needs a confirmation."""
    target = await _target(callback, session, settings)
    if target is None:
        return
    group, slot, _ = target
    current = await schedule.holding(session, group.id, slot)
    holder = current.daily_user
    if holder is not None and holder.id != user.id and not callback.data.endswith(f":{holder.id}"):
        await _edit(
            callback,
            texts.confirm_daily(group, slot, holder),
            kb.schedule_confirm_daily(group, slot, holder),
        )
        await callback.answer()
        return
    try:
        replaced = await schedule.take_daily(
            session, group.id, slot, user, holder.id if holder else None
        )
    except ScheduleChanged:
        await _show_grid(callback, session, settings, texts.SLOT_CHANGED, alert=True)
        return
    if replaced is not None and replaced.id == user.id:
        replaced = None
    await _done(
        callback, session, settings, bot, replaced,
        texts.daily_lost(group, slot, user), texts.daily_booked(group, slot),
    )


@router.callback_query(F.data.startswith("gr:nod:"))
async def daily_dropped(
    callback: CallbackQuery, session: AsyncSession, settings: Settings, user: User, bot: Bot
) -> None:
    """The holder cancels their daily booking; an admin can cancel anybody's."""
    target = await _target(callback, session, settings)
    if target is None:
        return
    group, slot, _ = target
    holder_id = _expected(callback)
    if holder_id != user.id and user.role != Role.ADMIN.value:
        await callback.answer(texts.FORBIDDEN, show_alert=True)
        return
    try:
        holder = await schedule.drop_daily(session, group.id, slot, holder_id)
    except ScheduleChanged:
        await _show_grid(callback, session, settings, texts.SLOT_CHANGED, alert=True)
        return
    await _done(
        callback, session, settings, bot, holder if holder.id != user.id else None,
        texts.daily_cancelled(group, slot, user), texts.daily_removed(group, slot),
    )
