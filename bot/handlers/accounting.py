"""Accountant flow: monthly reports, briquette price, edit journal."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from .. import keyboards as kb
from .. import periods, reports, texts
from ..config import Settings
from ..filters import PLAIN_TEXT, RoleFilter
from ..models import Role, User
from ..services import billing, loads, stats

router = Router(name="accounting")
router.message.filter(RoleFilter(Role.ACCOUNTANT))
router.callback_query.filter(RoleFilter(Role.ACCOUNTANT))


class PriceInput(StatesGroup):
    value = State()


def _file_name(template: str, period: periods.Period) -> str:
    return template.format(
        first=period.first_day.strftime("%Y%m%d"), last=period.last_day.strftime("%Y%m%d")
    )


@router.message(F.text == texts.BTN_REPORTS)
async def menu_reports(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(texts.REPORTS_MENU, reply_markup=kb.reports_menu())


@router.callback_query(F.data.startswith("ac:month:"))
async def month_report(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    period = periods.month(settings.tz, int(callback.data.split(":")[2]))
    totals = await stats.boiler_totals(session, period)
    loads_list = await stats.loads_in_period(session, period)
    price_row = await billing.current_price(session)
    price = price_row.price_per_ton if price_row else None
    await callback.message.answer(texts.month_report(period, totals, price))
    if loads_list:
        today = datetime.now(settings.tz).date()
        await callback.message.answer_document(
            BufferedInputFile(
                reports.month_workbook(period, totals, loads_list, price, settings.tz, today),
                filename=_file_name(texts.MONTH_FILE, period),
            )
        )
    await callback.answer()


@router.callback_query(F.data == "ac:price")
async def price_ask(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    current = await billing.current_price(session)
    await state.set_state(PriceInput.value)
    await callback.message.answer(
        texts.price_prompt(
            current.price_per_ton if current else None, current.valid_from if current else None
        )
    )
    await callback.answer()


@router.message(StateFilter(PriceInput.value), PLAIN_TEXT)
async def price_entered(
    message: Message, state: FSMContext, session: AsyncSession, user: User, settings: Settings
) -> None:
    try:
        price = Decimal(message.text.strip().replace(" ", "").replace(",", "."))
    except InvalidOperation:
        price = Decimal(0)
    if not price.is_finite() or price <= 0 or price >= Decimal("100000000"):
        await message.answer(texts.BAD_PRICE)
        return
    price = price.quantize(Decimal("0.01"))
    await state.clear()
    await billing.set_price(session, price, user.id, datetime.now(settings.tz).date())
    await message.answer(texts.price_saved(price))


@router.callback_query(F.data == "ac:journal")
async def journal(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    edits = await loads.recent_edits(session)
    text = texts.journal(edits, settings.tz) if edits else texts.JOURNAL_EMPTY
    await callback.message.answer(text)
    await callback.answer()
