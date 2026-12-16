"""The "Management" menu: registries of boilers and houses.

Users and load norms are reached from the same menu (handlers in admin.py),
and so are premises (premises.py). Everything is for admins, except premises:
accountants manage them too, so they get the menu with that single section.
"""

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
from ..filters import PLAIN_TEXT, RoleFilter
from ..models import Boiler, House, Role, User
from ..services import app_settings, registry, schedule

router = Router(name="manage")
router.message.filter(RoleFilter())
router.callback_query.filter(RoleFilter())

# The menu itself is also open to accountants
menu_router = Router(name="manage-menu")
menu_router.message.filter(RoleFilter(Role.ACCOUNTANT))
menu_router.callback_query.filter(RoleFilter(Role.ACCOUNTANT))


class BoilerInput(StatesGroup):
    new = State()
    rename = State()


class HouseInput(StatesGroup):
    new = State()
    rename = State()


def _registry_error(error: registry.RegistryError, duplicate: str) -> str:
    return duplicate if error.reason == registry.RegistryError.DUPLICATE else texts.BAD_REGISTRY_NAME


# --- menu --------------------------------------------------------------------
async def _menu(session: AsyncSession, settings: Settings, user: User):
    is_open = await app_settings.get_bool(session, app_settings.OPEN_ACCESS, settings.open_access)
    return kb.manage_menu(is_open, user.role)


@menu_router.message(F.text == texts.BTN_MANAGE)
async def menu_manage(
    message: Message, state: FSMContext, session: AsyncSession, settings: Settings, user: User
) -> None:
    await state.clear()
    await message.answer(texts.MANAGE_MENU, reply_markup=await _menu(session, settings, user))


@menu_router.callback_query(F.data == "mg:menu")
async def manage_menu(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: Settings,
    user: User,
) -> None:
    await state.clear()
    await callback.message.edit_text(
        texts.MANAGE_MENU, reply_markup=await _menu(session, settings, user)
    )
    await callback.answer()


@router.callback_query(F.data == "mg:open")
async def toggle_open_access(
    callback: CallbackQuery, session: AsyncSession, settings: Settings
) -> None:
    """Flip "open access": whether newcomers get the read-only role by themselves."""
    is_open = await app_settings.get_bool(session, app_settings.OPEN_ACCESS, settings.open_access)
    await app_settings.set_bool(session, app_settings.OPEN_ACCESS, not is_open)
    await callback.message.edit_text(texts.MANAGE_MENU, reply_markup=kb.manage_menu(not is_open))
    await callback.answer(
        texts.OPEN_ACCESS_OFF if is_open else texts.OPEN_ACCESS_ON, show_alert=True
    )


# --- warnings about free slots -----------------------------------------------
async def _show_alerts(callback: CallbackQuery, session: AsyncSession) -> None:
    groups = await schedule.list_groups(session)
    switches = await schedule.alert_switches(session, [g.id for g in groups])
    await callback.message.edit_text(
        texts.ALERTS_MENU if groups else texts.NO_BOILERS,
        reply_markup=kb.alerts_menu(groups, switches),
    )
    await callback.answer()


@router.callback_query(F.data == "mg:alerts")
async def alerts_menu(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await _show_alerts(callback, session)


@router.callback_query(F.data.startswith("mg:al:"))
async def alert_toggle(callback: CallbackQuery, session: AsyncSession) -> None:
    """Flip the warning of one column and hour; an outdated button only redraws."""
    group_id, hour = map(int, callback.data.split(":")[2:])
    if group_id in {g.id for g in await schedule.list_groups(session)}:
        await schedule.toggle_alert(session, group_id, hour)
    await _show_alerts(callback, session)


# --- boilers -----------------------------------------------------------------
async def _boiler(callback: CallbackQuery, session: AsyncSession) -> Boiler | None:
    boiler = await registry.get_boiler(session, int(callback.data.split(":")[2]))
    if boiler is None:
        await callback.answer(texts.BOILER_NOT_FOUND, show_alert=True)
    return boiler


@router.callback_query(F.data == "mg:boilers")
async def boilers(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await callback.message.edit_text(
        texts.BOILERS_MENU, reply_markup=kb.boilers_registry(await registry.list_boilers(session))
    )
    await callback.answer()


@router.callback_query(F.data.startswith("bl:c:"))
async def boiler_card(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    boiler = await _boiler(callback, session)
    if boiler is None:
        return
    await callback.message.edit_text(texts.boiler_card(boiler), reply_markup=kb.boiler_card(boiler))
    await callback.answer()


@router.callback_query(F.data == "bl:add")
async def boiler_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(BoilerInput.new)
    await callback.message.answer(texts.ASK_BOILER_NAME)
    await callback.answer()


@router.callback_query(F.data.startswith("bl:n:"))
async def boiler_rename(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    boiler = await _boiler(callback, session)
    if boiler is None:
        return
    await state.set_state(BoilerInput.rename)
    await state.update_data(boiler_id=boiler.id)
    await callback.message.answer(texts.ASK_BOILER_NAME)
    await callback.answer()


@router.message(StateFilter(BoilerInput.new, BoilerInput.rename), PLAIN_TEXT)
async def boiler_name_entered(message: Message, state: FSMContext, session: AsyncSession) -> None:
    try:
        if await state.get_state() == BoilerInput.new.state:
            boiler = await registry.create_boiler(session, message.text)
        else:
            data = await state.get_data()
            boiler = await registry.get_boiler(session, data["boiler_id"])
            if boiler is None:
                await state.clear()
                await message.answer(texts.BOILER_NOT_FOUND)
                return
            await registry.rename_boiler(session, boiler, message.text)
    except registry.RegistryError as error:
        await message.answer(_registry_error(error, texts.BOILER_DUPLICATE))
        return
    await state.clear()
    await message.answer(texts.boiler_card(boiler), reply_markup=kb.boiler_card(boiler))


async def _show_boiler_houses(callback: CallbackQuery, session: AsyncSession, boiler: Boiler) -> None:
    houses = await registry.list_houses(session)
    await callback.message.edit_text(
        texts.boiler_houses(boiler), reply_markup=kb.boiler_houses(boiler, houses)
    )


@router.callback_query(F.data.startswith("bl:h:"))
async def boiler_houses(callback: CallbackQuery, session: AsyncSession) -> None:
    boiler = await _boiler(callback, session)
    if boiler is None:
        return
    await _show_boiler_houses(callback, session, boiler)
    await callback.answer()


@router.callback_query(F.data.startswith("bl:t:"))
async def boiler_toggle_house(callback: CallbackQuery, session: AsyncSession) -> None:
    boiler = await _boiler(callback, session)
    if boiler is None:
        return
    house = await registry.get_house(session, int(callback.data.split(":")[3]))
    if house is None:
        await callback.answer(texts.HOUSE_NOT_FOUND, show_alert=True)
        return
    linked = house.boiler_id == boiler.id
    await registry.set_house_boiler(session, house, None if linked else boiler.id)
    await session.refresh(boiler)
    await _show_boiler_houses(callback, session, boiler)
    await callback.answer()


@router.callback_query(F.data.startswith("bl:w:"))
async def boiler_tended_with(callback: CallbackQuery, session: AsyncSession) -> None:
    """Which boiler this one shares a column of the stoking schedule with."""
    boiler = await _boiler(callback, session)
    if boiler is None:
        return
    leads = [g.boilers[0] for g in await schedule.list_groups(session) if g.id != boiler.id]
    await callback.message.edit_text(
        texts.choose_tended_with(boiler), reply_markup=kb.boiler_tended_with(boiler, leads)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("bl:sw:"))
async def boiler_set_tended_with(callback: CallbackQuery, session: AsyncSession) -> None:
    boiler = await _boiler(callback, session)
    if boiler is None:
        return
    lead_id = int(callback.data.split(":")[3]) or None
    leads = {g.id for g in await schedule.list_groups(session)} - {boiler.id}
    if lead_id is not None and lead_id not in leads:
        await callback.answer(texts.BOILER_NOT_FOUND, show_alert=True)
        return
    await schedule.set_tended_with(session, boiler, lead_id)
    await callback.message.edit_text(texts.boiler_card(boiler), reply_markup=kb.boiler_card(boiler))
    await callback.answer()


@router.callback_query(F.data.startswith("bl:d:"))
async def boiler_delete_ask(callback: CallbackQuery, session: AsyncSession) -> None:
    boiler = await _boiler(callback, session)
    if boiler is None:
        return
    count = await registry.boiler_loads_count(session, boiler.id)
    await callback.message.edit_text(
        texts.confirm_boiler_delete(boiler, count), reply_markup=kb.boiler_confirm_delete(boiler)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("bl:dd:"))
async def boiler_delete(callback: CallbackQuery, session: AsyncSession) -> None:
    boiler = await _boiler(callback, session)
    if boiler is None:
        return
    archived = await registry.delete_boiler(session, boiler)
    await callback.message.edit_text(
        texts.BOILERS_MENU, reply_markup=kb.boilers_registry(await registry.list_boilers(session))
    )
    await callback.answer(texts.BOILER_ARCHIVED if archived else texts.BOILER_DELETED, show_alert=True)


# --- houses ------------------------------------------------------------------
async def _house(callback: CallbackQuery, session: AsyncSession) -> House | None:
    house = await registry.get_house(session, int(callback.data.split(":")[2]))
    if house is None:
        await callback.answer(texts.HOUSE_NOT_FOUND, show_alert=True)
    return house


async def _house_card(session: AsyncSession, house: House) -> tuple[str, object]:
    count = await registry.house_premises_count(session, house.id)
    return texts.house_card(house, count), kb.house_card(house)


@router.callback_query(F.data == "mg:houses")
async def houses(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await callback.message.edit_text(
        texts.HOUSES_MENU, reply_markup=kb.houses_registry(await registry.list_houses(session))
    )
    await callback.answer()


@router.callback_query(F.data.startswith("hs:c:"))
async def house_card(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    house = await _house(callback, session)
    if house is None:
        return
    text, markup = await _house_card(session, house)
    await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data == "hs:add")
async def house_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(HouseInput.new)
    await callback.message.answer(texts.ASK_HOUSE_NAME)
    await callback.answer()


@router.callback_query(F.data.startswith("hs:n:"))
async def house_rename(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    house = await _house(callback, session)
    if house is None:
        return
    await state.set_state(HouseInput.rename)
    await state.update_data(house_id=house.id)
    await callback.message.answer(texts.ASK_HOUSE_NAME)
    await callback.answer()


@router.message(StateFilter(HouseInput.new, HouseInput.rename), PLAIN_TEXT)
async def house_name_entered(message: Message, state: FSMContext, session: AsyncSession) -> None:
    try:
        if await state.get_state() == HouseInput.new.state:
            house = await registry.create_house(session, message.text)
        else:
            data = await state.get_data()
            house = await registry.get_house(session, data["house_id"])
            if house is None:
                await state.clear()
                await message.answer(texts.HOUSE_NOT_FOUND)
                return
            await registry.rename_house(session, house, message.text)
    except registry.RegistryError as error:
        await message.answer(_registry_error(error, texts.HOUSE_DUPLICATE))
        return
    await state.clear()
    text, markup = await _house_card(session, house)
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("hs:b:"))
async def house_boiler(callback: CallbackQuery, session: AsyncSession) -> None:
    house = await _house(callback, session)
    if house is None:
        return
    await callback.message.edit_text(
        texts.CHOOSE_HOUSE_BOILER.format(house=house.code),
        reply_markup=kb.house_boiler_choice(house, await registry.list_boilers(session)),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("hs:sb:"))
async def house_set_boiler(callback: CallbackQuery, session: AsyncSession) -> None:
    house = await _house(callback, session)
    if house is None:
        return
    boiler_id = int(callback.data.split(":")[3])
    if boiler_id and await registry.get_boiler(session, boiler_id) is None:
        await callback.answer(texts.BOILER_NOT_FOUND, show_alert=True)
        return
    await registry.set_house_boiler(session, house, boiler_id or None)
    text, markup = await _house_card(session, house)
    await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("hs:d:"))
async def house_delete_ask(callback: CallbackQuery, session: AsyncSession) -> None:
    house = await _house(callback, session)
    if house is None:
        return
    count = await registry.house_premises_count(session, house.id)
    await callback.message.edit_text(
        texts.confirm_house_delete(house, count), reply_markup=kb.house_confirm_delete(house)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("hs:dd:"))
async def house_delete(callback: CallbackQuery, session: AsyncSession) -> None:
    house = await _house(callback, session)
    if house is None:
        return
    await registry.delete_house(session, house)
    await callback.message.edit_text(
        texts.HOUSES_MENU, reply_markup=kb.houses_registry(await registry.list_houses(session))
    )
    await callback.answer(texts.HOUSE_DELETED, show_alert=True)
