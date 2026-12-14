"""Premises of the houses: listing, adding, editing, Excel import/export.

Available to accountants and administrators.
"""

from __future__ import annotations

import io

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from .. import keyboards as kb
from .. import reports, texts
from ..filters import PLAIN_TEXT, RoleFilter
from ..models import Premise, Role
from ..services import premises, registry

router = Router(name="premises")
router.message.filter(RoleFilter(Role.ACCOUNTANT))
router.callback_query.filter(RoleFilter(Role.ACCOUNTANT))

MAX_FILE_BYTES = 2 * 1024 * 1024

_ERRORS = {
    premises.PremiseError.NAME: texts.BAD_PREMISE_NAME,
    premises.PremiseError.AREA: texts.BAD_PREMISE_AREA,
    premises.PremiseError.DUPLICATE: texts.PREMISE_DUPLICATE,
}


class PremiseAdd(StatesGroup):
    name = State()
    area = State()
    kind = State()


class PremiseEdit(StatesGroup):
    name = State()
    area = State()


class HouseTotal(StatesGroup):
    area = State()


# --- screens -----------------------------------------------------------------
async def _houses_screen(session: AsyncSession) -> tuple[str, object]:
    houses = await registry.list_houses(session)
    rows = [(h, await premises.list_for_house(session, h.id)) for h in houses]
    return texts.houses_overview(rows), kb.premises_houses(houses)


async def _house_screen(session: AsyncSession, house_id: int, page: int = 0) -> tuple[str, object] | None:
    house = await registry.get_house(session, house_id)
    if house is None:
        return None
    units = await premises.list_for_house(session, house_id)
    pages = max(1, -(-len(units) // kb.PREMISES_PAGE_SIZE))
    page = min(max(page, 0), pages - 1)
    chunk = units[page * kb.PREMISES_PAGE_SIZE : (page + 1) * kb.PREMISES_PAGE_SIZE]
    return (
        texts.house_premises(house, units, page, pages),
        kb.premises_list(house, chunk, page, pages),
    )


async def _premise(callback: CallbackQuery, session: AsyncSession) -> Premise | None:
    premise = await premises.get(session, int(callback.data.split(":")[2]))
    if premise is None:
        await callback.answer(texts.PREMISE_NOT_FOUND, show_alert=True)
    return premise


# --- navigation --------------------------------------------------------------
@router.message(F.text == texts.BTN_PREMISES)
async def menu_premises(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    text, markup = await _houses_screen(session)
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data == "pr:houses")
async def houses(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    text, markup = await _houses_screen(session)
    await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("pr:h:"))
async def house(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    _, _, house_id, page = callback.data.split(":")
    screen = await _house_screen(session, int(house_id), int(page))
    if screen is None:
        await callback.answer(texts.PREMISE_NOT_FOUND, show_alert=True)
        return
    await callback.message.edit_text(screen[0], reply_markup=screen[1])
    await callback.answer()


@router.callback_query(F.data.startswith("pr:c:"))
async def card(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    premise = await _premise(callback, session)
    if premise is None:
        return
    await callback.message.edit_text(texts.premise_card(premise), reply_markup=kb.premise_card(premise))
    await callback.answer()


# --- adding ------------------------------------------------------------------
@router.callback_query(F.data.startswith("pr:add:"))
async def add_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(PremiseAdd.name)
    await state.update_data(house_id=int(callback.data.split(":")[2]))
    await callback.message.answer(texts.ASK_PREMISE_NAME)
    await callback.answer()


@router.message(StateFilter(PremiseAdd.name), PLAIN_TEXT)
async def add_name(message: Message, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    try:
        name = premises.clean_name(message.text)
        if await premises.name_taken(session, data["house_id"], name, None):
            raise premises.PremiseError(premises.PremiseError.DUPLICATE)
    except premises.PremiseError as error:
        await message.answer(_ERRORS[error.reason])
        return
    await state.update_data(name=name)
    await state.set_state(PremiseAdd.area)
    await message.answer(texts.ASK_PREMISE_AREA)


@router.message(StateFilter(PremiseAdd.area), PLAIN_TEXT)
async def add_area(message: Message, state: FSMContext) -> None:
    try:
        area = premises.parse_area(message.text)
    except premises.PremiseError as error:
        await message.answer(_ERRORS[error.reason])
        return
    await state.update_data(area=str(area))
    await state.set_state(PremiseAdd.kind)
    await message.answer(texts.ASK_PREMISE_KIND, reply_markup=kb.premise_kind())


@router.callback_query(F.data.startswith("pr:new:"))
async def add_kind(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    if await state.get_state() != PremiseAdd.kind.state or "area" not in data:
        await callback.answer(texts.INPUT_EXPIRED, show_alert=True)
        return
    await state.clear()
    try:
        premise = await premises.create(
            session,
            data["house_id"],
            data["name"],
            premises.parse_area(data["area"]),
            callback.data.endswith(":1"),
        )
    except premises.PremiseError as error:
        await callback.message.edit_text(_ERRORS[error.reason])
        await callback.answer()
        return
    premise = await premises.get(session, premise.id)
    await callback.message.edit_text(texts.premise_card(premise), reply_markup=kb.premise_card(premise))
    await callback.answer(texts.PREMISE_SAVED)


# --- editing -----------------------------------------------------------------
@router.callback_query(F.data.startswith("pr:n:"))
async def rename_start(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    premise = await _premise(callback, session)
    if premise is None:
        return
    await state.set_state(PremiseEdit.name)
    await state.update_data(premise_id=premise.id)
    await callback.message.answer(texts.ASK_PREMISE_NAME)
    await callback.answer()


@router.callback_query(F.data.startswith("pr:a:"))
async def area_start(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    premise = await _premise(callback, session)
    if premise is None:
        return
    await state.set_state(PremiseEdit.area)
    await state.update_data(premise_id=premise.id)
    await callback.message.answer(texts.ASK_PREMISE_AREA)
    await callback.answer()


@router.message(StateFilter(PremiseEdit.name, PremiseEdit.area), PLAIN_TEXT)
async def edit_value(message: Message, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    premise = await premises.get(session, data["premise_id"])
    if premise is None:
        await state.clear()
        await message.answer(texts.PREMISE_NOT_FOUND)
        return
    try:
        if await state.get_state() == PremiseEdit.name.state:
            await premises.rename(session, premise, premises.clean_name(message.text))
        else:
            await premises.set_area(session, premise, premises.parse_area(message.text))
    except premises.PremiseError as error:
        await message.answer(_ERRORS[error.reason])
        return
    await state.clear()
    await message.answer(texts.premise_card(premise), reply_markup=kb.premise_card(premise))


@router.callback_query(F.data.startswith("pr:t:"))
async def toggle_kind(callback: CallbackQuery, session: AsyncSession) -> None:
    premise = await _premise(callback, session)
    if premise is None:
        return
    await premises.toggle_residential(session, premise)
    await callback.message.edit_text(texts.premise_card(premise), reply_markup=kb.premise_card(premise))
    await callback.answer(texts.PREMISE_SAVED)


@router.callback_query(F.data.startswith("pr:d:"))
async def delete_ask(callback: CallbackQuery, session: AsyncSession) -> None:
    premise = await _premise(callback, session)
    if premise is None:
        return
    await callback.message.edit_text(
        texts.CONFIRM_PREMISE_DELETE.format(name=premise.name),
        reply_markup=kb.premise_confirm_delete(premise),
        parse_mode=None,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("pr:dd:"))
async def delete(callback: CallbackQuery, session: AsyncSession) -> None:
    premise = await _premise(callback, session)
    if premise is None:
        return
    house_id = premise.house_id
    await premises.delete(session, premise)
    text, markup = await _house_screen(session, house_id)
    await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer(texts.PREMISE_DELETED)


# --- explicit total area of a house -----------------------------------------
@router.callback_query(F.data.startswith("pr:ht:"))
async def house_total_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(HouseTotal.area)
    await state.update_data(house_id=int(callback.data.split(":")[2]))
    await callback.message.answer(texts.ASK_HOUSE_TOTAL)
    await callback.answer()


@router.message(StateFilter(HouseTotal.area), PLAIN_TEXT)
async def house_total_entered(message: Message, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    house = await registry.get_house(session, data["house_id"])
    raw = message.text.strip().replace(",", ".")
    try:
        area = None if raw in ("0", "0.0") else premises.parse_area(raw)
    except premises.PremiseError as error:
        await message.answer(_ERRORS[error.reason])
        return
    await state.clear()
    house.total_area = area
    await session.commit()
    text, markup = await _house_screen(session, house.id)
    await message.answer(texts.HOUSE_TOTAL_SAVED)
    await message.answer(text, reply_markup=markup)


# --- Excel / CSV import and export --------------------------------------------------------------
@router.message(F.document)
async def table_file(message: Message, state: FSMContext, session: AsyncSession, bot: Bot) -> None:
    await state.clear()
    document = message.document
    if document.file_size and document.file_size > MAX_FILE_BYTES:
        await message.answer(texts.TABLE_BAD_FILE)
        return
    buffer = io.BytesIO()
    await bot.download(document, destination=buffer)
    raw = buffer.getvalue()
    try:
        if premises.is_xlsx(raw):
            rows = premises.parse_xlsx(raw)
        else:
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("cp1251")
            rows = premises.parse_csv(text)
        result = await premises.apply_table(session, rows)
    except UnicodeDecodeError:
        await message.answer(texts.TABLE_BAD_FILE)
        return
    except premises.UnknownHouseError as error:
        await message.answer(texts.unknown_house(error.line, error.house, error.known))
        return
    except premises.TableFormatError as error:
        await message.answer(texts.table_error(error.line, error.reason))
        return
    await message.answer(texts.premises_imported(result.premises, result.house_totals))


@router.callback_query(F.data == "pr:export")
async def export(callback: CallbackQuery, session: AsyncSession) -> None:
    houses = await registry.list_houses(session)
    rows = [(h, await premises.list_for_house(session, h.id)) for h in houses]
    await callback.message.answer_document(
        BufferedInputFile(reports.premises_workbook(rows), filename=texts.PREMISES_FILE),
        caption=texts.PREMISES_EXPORT_CAPTION,
    )
    await callback.answer()
