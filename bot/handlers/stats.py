"""Consumption summaries available to every registered user."""

from __future__ import annotations

from datetime import date

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from .. import keyboards as kb
from .. import periods, texts
from ..config import Settings
from ..filters import ANY_ROLE, PLAIN_TEXT, RoleFilter
from ..models import User
from ..periods import Period
from ..services import norms, registry, stats
from ..weather import WeatherClient

router = Router(name="stats")
router.message.filter(RoleFilter(*ANY_ROLE))
router.callback_query.filter(RoleFilter(*ANY_ROLE))


class StatsInput(StatesGroup):
    period = State()


def _preset(key: str, settings: Settings) -> Period | None:
    if key == "today":
        return periods.today(settings.tz)
    if key == "month":
        return periods.month(settings.tz)
    if key == "prev":
        return periods.month(settings.tz, -1)
    return None


@router.message(F.text == texts.BTN_JOURNAL)
async def day_journal(
    message: Message, state: FSMContext, session: AsyncSession, settings: Settings
) -> None:
    """Today's loads of every boiler as a plain message."""
    await state.clear()
    period = periods.today(settings.tz)
    await message.answer(
        texts.day_journal(
            await registry.list_boilers(session, include_archived=True),
            await stats.loads_in_period(session, period),
            settings.tz,
        )
    )


@router.message(F.text == texts.BTN_NORMS)
async def norms_overview(
    message: Message, state: FSMContext, session: AsyncSession, weather: WeatherClient
) -> None:
    """Read-only norms for every role; editing is in the admin's management menu.

    The row that applies at the current outdoor temperature is highlighted.
    """
    await state.clear()
    temp = await weather.current_temp()
    tables, current = [], set()
    for boiler in await registry.list_boilers(session):
        tables.append((boiler, await norms.list_for_boiler(session, boiler.id)))
        match = await norms.find(session, boiler.id, temp)
        if match is not None:
            current.add(match.id)
    await message.answer(texts.norms_overview(tables, temp, frozenset(current)))


@router.message(F.text == texts.BTN_ACCOUNT)
async def menu_account(message: Message, state: FSMContext, user: User) -> None:
    await state.clear()
    await message.answer(texts.ACCOUNT_MENU, reply_markup=kb.account_menu(user.role))


@router.callback_query(F.data == "acc:stats")
async def menu_stats(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.message.answer(texts.CHOOSE_PERIOD, reply_markup=kb.stats_periods())
    await callback.answer()


@router.callback_query(F.data.startswith("st:p:"))
async def period_chosen(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, settings: Settings
) -> None:
    key = callback.data.split(":")[2]
    if key == "custom":
        await state.set_state(StatsInput.period)
        await callback.message.answer(texts.ASK_PERIOD)
        await callback.answer()
        return
    period = _preset(key, settings)
    if period is None:
        await callback.answer()
        return
    await state.clear()
    await callback.message.edit_text(
        texts.choose_scope(period),
        reply_markup=kb.stats_scopes(key, await registry.list_boilers(session)),
    )
    await callback.answer()


@router.message(StateFilter(StatsInput.period), PLAIN_TEXT)
async def period_entered(
    message: Message, state: FSMContext, session: AsyncSession, settings: Settings
) -> None:
    try:
        period = periods.parse_period(message.text, settings.tz)
    except ValueError:
        await message.answer(texts.BAD_PERIOD)
        return
    # Leave the input state but keep the chosen dates for the scope step
    await state.set_state(None)
    await state.update_data(
        first=period.first_day.isoformat(), last=period.last_day.isoformat()
    )
    await message.answer(
        texts.choose_scope(period),
        reply_markup=kb.stats_scopes("custom", await registry.list_boilers(session)),
    )


@router.callback_query(F.data.startswith("st:s:"))
async def scope_chosen(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, settings: Settings
) -> None:
    _, _, key, scope = callback.data.split(":")
    if key == "custom":
        data = await state.get_data()
        if "first" not in data:
            await callback.answer(texts.PERIOD_EXPIRED, show_alert=True)
            return
        period = periods.from_dates(
            date.fromisoformat(data["first"]), date.fromisoformat(data["last"]), settings.tz
        )
    else:
        period = _preset(key, settings)
        if period is None:
            await callback.answer()
            return
    boiler_id = None if scope == "all" else int(scope)

    totals = await stats.boiler_totals(session, period, boiler_id)
    text = texts.stats_summary(period, totals)
    if boiler_id is not None:
        if period.is_single_day:
            text += "\n" + texts.stats_loads(
                await stats.loads_in_period(session, period, boiler_id), settings.tz
            )
        else:
            text += "\n" + texts.stats_daily(
                await stats.daily_totals(session, period, settings.tz.key, boiler_id)
            )
    await callback.message.answer(text.rstrip())
    await callback.answer()
