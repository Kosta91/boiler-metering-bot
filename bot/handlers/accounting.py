"""Accountant flow: monthly reports and the edit journal."""

from __future__ import annotations

from datetime import datetime

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from .. import keyboards as kb
from .. import periods, reports, texts
from ..config import Settings
from ..filters import RoleFilter
from ..models import Role
from ..services import loads, stats, stock

router = Router(name="accounting")
router.message.filter(RoleFilter(Role.ACCOUNTANT))
router.callback_query.filter(RoleFilter(Role.ACCOUNTANT))


def _file_name(template: str, period: periods.Period) -> str:
    return template.format(
        first=period.first_day.strftime("%Y%m%d"), last=period.last_day.strftime("%Y%m%d")
    )


@router.callback_query(F.data == "acc:reports")
async def menu_reports(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.message.answer(texts.REPORTS_MENU, reply_markup=kb.reports_menu())
    await callback.answer()


@router.callback_query(F.data.startswith("ac:month:"))
async def month_report(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    period = periods.month(settings.tz, int(callback.data.split(":")[2]))
    totals = await stats.boiler_totals(session, period)
    loads_list = await stats.loads_in_period(session, period)
    # Fuel cost by the prices of the stock deliveries the loads were taken from (FIFO)
    costs = await stock.period_costs(session, period.start, period.end)
    await callback.message.answer(texts.month_report(period, totals, costs))
    if loads_list:
        today = datetime.now(settings.tz).date()
        await callback.message.answer_document(
            BufferedInputFile(
                reports.month_workbook(period, totals, loads_list, costs, settings.tz, today),
                filename=_file_name(texts.MONTH_FILE, period),
            )
        )
    await callback.answer()


@router.callback_query(F.data == "ac:journal")
async def journal(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    edits = await loads.recent_edits(session)
    text = texts.journal(edits, settings.tz) if edits else texts.JOURNAL_EMPTY
    await callback.message.answer(text)
    await callback.answer()
