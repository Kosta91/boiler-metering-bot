"""Stoker flow: entering loads and correcting them."""

from __future__ import annotations

import re
from decimal import Decimal

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from .. import keyboards as kb
from .. import periods, texts
from ..config import Settings
from ..filters import PLAIN_TEXT, RoleFilter
from ..models import Boiler, Load, Role, User
from ..parsing import ParseError, parse_kg, parse_load
from ..services import loads, norms, registry, stats
from ..weather import WeatherClient

router = Router(name="loads")
router.message.filter(RoleFilter(Role.STOKER))
router.callback_query.filter(RoleFilter(Role.STOKER))


class LoadInput(StatesGroup):
    kg = State()


class LoadEditing(StatesGroup):
    kg = State()


# A bare weight such as "40", "40,5" or "40 kg" (also with the Cyrillic unit)
_WEIGHT_ONLY_RE = re.compile(r"\s*\d+(?:[.,]\d+)?\s*(?:kg|\u043a\u0433)?\.?\s*", re.IGNORECASE)


async def _resolve(session: AsyncSession, text: str, max_kg: Decimal) -> tuple[Boiler, Decimal]:
    """Parse "boiler-kg" and find the boiler in the registry."""
    parsed = parse_load(text, max_kg)
    boiler = await registry.boiler_by_code(session, parsed.boiler_code)
    if boiler is None:
        raise ParseError(ParseError.BOILER, parsed.boiler_code)
    return boiler, parsed.kg


async def _reply_error(message: Message, session: AsyncSession, error: ParseError) -> None:
    names = [boiler.code for boiler in await registry.list_boilers(session)]
    await message.answer(texts.parse_error(error, names))


def _can_edit(user: User, load: Load) -> bool:
    return user.role == Role.ADMIN.value or load.user_id == user.id


async def _store(
    session: AsyncSession,
    user: User,
    settings: Settings,
    boiler: Boiler,
    kg: Decimal,
    temp: float | None,
) -> tuple[str, object]:
    """Save the load and return the reply text with its keyboard."""
    load = await loads.add_load(
        session, boiler_id=boiler.id, kg=kg, user_id=user.id, temp_c=temp
    )
    today = await stats.boiler_totals(session, periods.today(settings.tz), boiler.id)
    return texts.load_saved(load, settings.tz, today[0].kg), kb.load_actions(load.id)


async def _submit(
    message: Message,
    session: AsyncSession,
    user: User,
    settings: Settings,
    weather: WeatherClient,
    boiler: Boiler,
    kg: Decimal,
) -> None:
    """Save the load, or ask for confirmation when it is outside the norm."""
    temp = await weather.current_temp()
    norm = await norms.find(session, boiler.id, temp)
    if norm is not None and not norms.within(norm, kg):
        await message.answer(
            texts.norm_mismatch(boiler, kg, temp, norm),
            reply_markup=kb.confirm_load(boiler.id, kg),
        )
        return
    text, markup = await _store(session, user, settings, boiler, kg, temp)
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("ld:ok:"))
async def load_confirmed(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    settings: Settings,
    weather: WeatherClient,
) -> None:
    _, _, boiler_id, raw_kg = callback.data.split(":")
    boiler = await registry.get_boiler(session, int(boiler_id))
    try:
        kg = parse_kg(raw_kg, settings.max_load_kg)
    except ParseError as error:
        await callback.message.edit_text(texts.parse_error(error))
        await callback.answer()
        return
    if boiler is None:
        await callback.answer(texts.LOAD_NOT_FOUND, show_alert=True)
        return
    # Remove the buttons first so that a double tap cannot record the load twice
    await callback.message.edit_reply_markup(reply_markup=None)
    text, markup = await _store(session, user, settings, boiler, kg, await weather.current_temp())
    await callback.message.answer(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data == "ld:no")
async def load_rejected(callback: CallbackQuery) -> None:
    await callback.message.edit_text(texts.LOAD_REJECTED)
    await callback.answer()


# --- entering a load via the menu -------------------------------------------
@router.message(F.text == texts.BTN_LOAD)
async def menu_load(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    boilers = await registry.list_boilers(session)
    if not boilers:
        await message.answer(texts.NO_BOILERS)
        return
    await message.answer(texts.CHOOSE_BOILER, reply_markup=kb.boilers_for_load(boilers))


@router.callback_query(F.data.startswith("ld:b:"))
async def boiler_chosen(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    boiler = await registry.get_boiler(session, int(callback.data.split(":")[2]))
    if boiler is None:
        await callback.answer(texts.BOILER_NOT_FOUND, show_alert=True)
        return
    await state.set_state(LoadInput.kg)
    await state.update_data(boiler_id=boiler.id)
    await callback.message.answer(texts.ask_kg(boiler))
    await callback.answer()


@router.message(StateFilter(LoadInput.kg), PLAIN_TEXT)
async def kg_entered(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: Settings,
    weather: WeatherClient,
) -> None:
    data = await state.get_data()
    try:
        if _WEIGHT_ONLY_RE.fullmatch(message.text):
            boiler = await registry.get_boiler(session, data["boiler_id"])
            if boiler is None:  # removed by an administrator in the meantime
                raise ParseError(ParseError.BOILER, "")
            kg = parse_kg(message.text, settings.max_load_kg)
        else:
            # A full "boiler-kg" message is accepted here as well
            boiler, kg = await _resolve(session, message.text, settings.max_load_kg)
    except ParseError as error:
        await _reply_error(message, session, error)
        return
    await state.clear()
    await _submit(message, session, user, settings, weather, boiler, kg)


# --- correcting loads --------------------------------------------------------
@router.message(F.text == texts.BTN_FIX)
async def menu_fix(
    message: Message, state: FSMContext, session: AsyncSession, user: User, settings: Settings
) -> None:
    await state.clear()
    author = None if user.role == Role.ADMIN.value else user.id
    recent = await loads.recent_loads(session, user_id=author)
    if not recent:
        await message.answer(texts.NO_LOADS_TO_FIX)
        return
    await message.answer(texts.CHOOSE_LOAD, reply_markup=kb.loads_list(recent, settings.tz))


async def _editable_load(
    callback: CallbackQuery, session: AsyncSession, user: User
) -> Load | None:
    load = await loads.get_load(session, int(callback.data.split(":")[2]))
    if load is None:
        await callback.answer(texts.LOAD_NOT_FOUND, show_alert=True)
        return None
    if not _can_edit(user, load):
        await callback.answer(texts.FORBIDDEN, show_alert=True)
        return None
    return load


@router.callback_query(F.data.startswith("ld:c:"))
async def load_card(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, settings: Settings
) -> None:
    await state.clear()
    load = await _editable_load(callback, session, user)
    if load is None:
        return
    await callback.message.edit_text(
        texts.load_card(load, settings.tz), reply_markup=kb.load_actions(load.id)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ld:e:"))
async def load_edit(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User
) -> None:
    load = await _editable_load(callback, session, user)
    if load is None:
        return
    await state.set_state(LoadEditing.kg)
    await state.update_data(load_id=load.id)
    await callback.message.answer(texts.ASK_NEW_KG.format(id=load.id, kg=texts.fmt_kg(load.kg)))
    await callback.answer()


@router.message(StateFilter(LoadEditing.kg), PLAIN_TEXT)
async def new_kg_entered(
    message: Message, state: FSMContext, session: AsyncSession, user: User, settings: Settings
) -> None:
    try:
        new_kg = parse_kg(message.text, settings.max_load_kg)
    except ParseError as error:
        await message.answer(texts.parse_error(error))
        return
    data = await state.get_data()
    await state.clear()
    load = await loads.get_load(session, data["load_id"])
    if load is None or not _can_edit(user, load):
        await message.answer(texts.LOAD_NOT_FOUND)
        return
    old_kg = load.kg
    if new_kg != old_kg:
        await loads.update_kg(session, load, new_kg, user.id)
    await message.answer(texts.load_updated(load, old_kg), reply_markup=kb.load_actions(load.id))


@router.callback_query(F.data.startswith("ld:d:"))
async def load_delete_ask(callback: CallbackQuery, session: AsyncSession, user: User) -> None:
    load = await _editable_load(callback, session, user)
    if load is None:
        return
    await callback.message.edit_text(
        texts.CONFIRM_DELETE.format(id=load.id, kg=texts.fmt_kg(load.kg)),
        reply_markup=kb.confirm_delete(load.id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ld:dd:"))
async def load_delete(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User
) -> None:
    await state.clear()
    load = await _editable_load(callback, session, user)
    if load is None:
        return
    await loads.delete_load(session, load, user.id)
    await callback.message.edit_text(texts.load_deleted(load.id))
    await callback.answer()


# --- free-text "boiler-kg" messages ------------------------------------------
@router.message(StateFilter(None), PLAIN_TEXT)
async def free_text_load(
    message: Message,
    session: AsyncSession,
    user: User,
    settings: Settings,
    weather: WeatherClient,
) -> None:
    try:
        boiler, kg = await _resolve(session, message.text, settings.max_load_kg)
    except ParseError as error:
        await _reply_error(message, session, error)
        return
    await _submit(message, session, user, settings, weather, boiler, kg)
