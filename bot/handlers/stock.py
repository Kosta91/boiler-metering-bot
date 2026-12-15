"""Briquette stock: everybody sees what is left, accountants and admins add deliveries."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from .. import keyboards as kb
from .. import texts
from ..config import Settings
from ..filters import ANY_ROLE, PLAIN_TEXT, RoleFilter
from ..models import Role, StockDelivery, User
from ..services import stock

router = Router(name="stock")

EVERYONE = RoleFilter(*ANY_ROLE)
KEEPERS = RoleFilter(Role.ACCOUNTANT)  # accountants and, as everywhere, admins


class StockInput(StatesGroup):
    tonnes = State()
    price = State()


def _is_keeper(user: User) -> bool:
    return user.role in (Role.ADMIN.value, Role.ACCOUNTANT.value)


async def _overview(session: AsyncSession, user: User) -> tuple[str, object]:
    markup = kb.stock_actions() if _is_keeper(user) else None
    return texts.stock_summary(await stock.summary(session)), markup


# --- viewing: every role -----------------------------------------------------
@router.callback_query(F.data == "acc:stock", EVERYONE)
async def menu_stock(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User
) -> None:
    await state.clear()
    text, markup = await _overview(session, user)
    await callback.message.answer(text, reply_markup=markup)
    await callback.answer()


# --- adding a delivery: accountant, admin ------------------------------------
@router.callback_query(F.data == "sk:add", KEEPERS)
async def delivery_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(StockInput.tonnes)
    await callback.message.answer(texts.ASK_STOCK_TONNES)
    await callback.answer()


@router.message(StateFilter(StockInput.tonnes), PLAIN_TEXT, KEEPERS)
async def delivery_tonnes(message: Message, state: FSMContext) -> None:
    try:
        tonnes = stock.parse_tonnes(message.text)
    except stock.StockError:
        await message.answer(texts.BAD_STOCK_TONNES)
        return
    await state.update_data(tonnes=str(tonnes))
    await state.set_state(StockInput.price)
    await message.answer(texts.ASK_STOCK_PRICE)


@router.message(StateFilter(StockInput.price), PLAIN_TEXT, KEEPERS)
async def delivery_price(
    message: Message, state: FSMContext, session: AsyncSession, user: User
) -> None:
    try:
        price = stock.parse_price(message.text)
    except stock.StockError:
        await message.answer(texts.BAD_STOCK_PRICE)
        return
    data = await state.get_data()
    await state.clear()
    delivery = await stock.add_delivery(session, stock.parse_tonnes(data["tonnes"]), price, user.id)
    text, markup = await _overview(session, user)
    await message.answer(texts.stock_added(delivery) + "\n\n" + text, reply_markup=markup)


# --- journal of deliveries ---------------------------------------------------
async def _show_journal(
    callback: CallbackQuery, session: AsyncSession, settings: Settings, edit: bool
) -> None:
    entries = await stock.journal(session)
    send = callback.message.edit_text if edit else callback.message.answer
    await send(texts.stock_journal(entries, settings.tz), reply_markup=kb.stock_journal(entries, settings.tz))


@router.callback_query(F.data == "sk:log", KEEPERS)
async def delivery_journal(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, settings: Settings
) -> None:
    await state.clear()
    await _show_journal(callback, session, settings, edit=False)
    await callback.answer()


async def _delivery(callback: CallbackQuery, session: AsyncSession) -> StockDelivery | None:
    delivery = await stock.get_delivery(session, int(callback.data.split(":")[2]))
    if delivery is None or delivery.is_deleted:
        await callback.answer(texts.STOCK_ENTRY_NOT_FOUND, show_alert=True)
        return None
    return delivery


@router.callback_query(F.data.startswith("sk:d:"), KEEPERS)
async def delivery_cancel_ask(
    callback: CallbackQuery, session: AsyncSession, settings: Settings
) -> None:
    delivery = await _delivery(callback, session)
    if delivery is None:
        return
    await callback.message.edit_text(
        texts.confirm_stock_cancel(delivery, settings.tz),
        reply_markup=kb.stock_confirm_cancel(delivery),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("sk:dd:"), KEEPERS)
async def delivery_cancel(
    callback: CallbackQuery, session: AsyncSession, user: User, settings: Settings
) -> None:
    delivery = await _delivery(callback, session)
    if delivery is None:
        return
    await stock.cancel_delivery(session, delivery, user.id)
    await _show_journal(callback, session, settings, edit=True)
    await callback.answer()


@router.callback_query(F.data == "sk:back", KEEPERS)
async def journal_back(
    callback: CallbackQuery, session: AsyncSession, settings: Settings
) -> None:
    await _show_journal(callback, session, settings, edit=True)
    await callback.answer()
