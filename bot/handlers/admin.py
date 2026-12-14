"""Administrator flow: users, roles and the recommended load table.

Both are opened from the management menu (see manage.py).
"""

from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from .. import keyboards as kb
from .. import texts
from ..config import Settings
from ..filters import PLAIN_TEXT, RoleFilter
from ..models import Role, User
from ..services import norms, registry, users

log = logging.getLogger(__name__)

router = Router(name="admin")
router.message.filter(RoleFilter())
router.callback_query.filter(RoleFilter())


def _is_env_admin(target: User, settings: Settings) -> bool:
    return target.tg_id is not None and target.tg_id in settings.admins


async def _notify(bot: Bot, target: User) -> None:
    """Best effort: the person may not have started the bot yet."""
    if target.tg_id is None:
        return
    try:
        await bot.send_message(
            target.tg_id,
            texts.ROLE_GRANTED_NOTICE.format(role=texts.ROLE_LABELS[target.role]),
        )
    except TelegramAPIError as exc:
        log.info("Could not notify user %s: %s", target.id, exc)


async def _refresh_name(bot: Bot, session: AsyncSession, target: User) -> None:
    """Replace the name taken from the admin's contact with the Telegram profile.

    Telegram answers only for people who have already opened the bot; for the
    others the contact name stays until their first message.
    """
    if target.tg_id is None:
        return
    try:
        chat = await bot.get_chat(target.tg_id)
    except TelegramAPIError as exc:
        log.info("Profile of user %s is not available yet: %s", target.id, exc)
        return
    await users.sync_profile(session, target, chat.full_name, chat.username)


# --- user list ---------------------------------------------------------------
@router.callback_query(F.data == "us:list")
async def users_list(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    counts = await users.group_counts(session)
    await callback.message.edit_text(
        texts.users_menu(counts[Role.USER.value]), reply_markup=kb.users_groups(counts)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("us:g:"))
async def users_group(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    """One role's users, a page at a time: open access makes the full list long."""
    await state.clear()
    _, _, group, page_raw = callback.data.split(":")
    if group not in users.GROUPS:
        await callback.answer(texts.USER_NOT_FOUND, show_alert=True)
        return
    count = (await users.group_counts(session))[group]
    pages = max(1, -(-count // kb.USERS_PAGE_SIZE))
    page = min(max(int(page_raw), 0), pages - 1)
    members = await users.list_group(session, group, page * kb.USERS_PAGE_SIZE, kb.USERS_PAGE_SIZE)
    await callback.message.edit_text(
        texts.users_group(group, count, page, pages),
        reply_markup=kb.users_group(members, group, page, pages),
    )
    await callback.answer()


@router.callback_query(F.data == "us:add")
async def add_hint(callback: CallbackQuery) -> None:
    await callback.message.answer(texts.ADD_USER_HINT)
    await callback.answer()


# --- adding a user by Telegram id (for people who hide their contact) ---------
class UserById(StatesGroup):
    tg_id = State()


@router.callback_query(F.data == "us:addid")
async def add_by_id(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(UserById.tg_id)
    await callback.message.answer(texts.ASK_USER_ID)
    await callback.answer()


@router.message(StateFilter(UserById.tg_id), PLAIN_TEXT)
async def user_id_entered(
    message: Message, state: FSMContext, session: AsyncSession, settings: Settings
) -> None:
    raw = message.text.strip()
    # Telegram user ids are positive and fit into 52 bits
    if not raw.isdigit() or not 0 < int(raw) < 2**52:
        await message.answer(texts.BAD_USER_ID)
        return
    tg_id = int(raw)
    if tg_id in settings.admins:
        await state.clear()
        await message.answer(texts.ENV_ADMIN_LOCKED)
        return
    existing = await users.get_by_tg_id(session, tg_id)
    if existing is not None:
        # Already known (e.g. came in through open access): show the card
        await state.clear()
        await message.answer(
            texts.user_card(existing, False), reply_markup=kb.user_card(existing, False)
        )
        return
    # Leave the input state but keep the pending user for the role step
    await state.set_state(None)
    await state.update_data(new_user={"tg_id": tg_id, "phone": None, "full_name": ""})
    await message.answer(
        texts.ask_role(f"ID {tg_id}", None, True), reply_markup=kb.roles_for_contact()
    )


# --- adding a user by shared contact ----------------------------------------
@router.message(F.contact)
async def contact_shared(message: Message, state: FSMContext, settings: Settings) -> None:
    contact = message.contact
    if contact.user_id is not None and contact.user_id in settings.admins:
        await message.answer(texts.ENV_ADMIN_LOCKED)
        return
    name = " ".join(filter(None, [contact.first_name, contact.last_name])).strip()
    phone = users.normalize_phone(contact.phone_number)
    await state.update_data(
        new_user={"tg_id": contact.user_id, "phone": phone, "full_name": name}
    )
    await message.answer(
        texts.ask_role(name or (phone or ""), phone, contact.user_id is not None),
        reply_markup=kb.roles_for_contact(),
    )


@router.callback_query(F.data.startswith("us:new:"))
async def new_user_role(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, bot: Bot
) -> None:
    choice = callback.data.split(":")[2]
    data = await state.get_data()
    pending = data.get("new_user")
    await state.update_data(new_user=None)
    if choice == "cancel":
        await callback.message.edit_text(texts.CANCELLED)
        await callback.answer()
        return
    if not pending:
        await callback.answer(texts.CONTACT_EXPIRED, show_alert=True)
        return
    target = await users.upsert(
        session,
        tg_id=pending["tg_id"],
        phone=pending["phone"],
        full_name=pending["full_name"],
        role=Role(choice),
    )
    await _refresh_name(bot, session, target)
    await callback.message.edit_text(texts.role_assigned(target))
    await callback.answer()
    await _notify(bot, target)


# --- user card ---------------------------------------------------------------
async def _target(callback: CallbackQuery, session: AsyncSession) -> User | None:
    target = await users.get(session, int(callback.data.split(":")[2]))
    if target is None:
        await callback.answer(texts.USER_NOT_FOUND, show_alert=True)
    return target


async def _show_card(callback: CallbackQuery, target: User, settings: Settings) -> None:
    locked = _is_env_admin(target, settings)
    await callback.message.edit_text(
        texts.user_card(target, locked), reply_markup=kb.user_card(target, locked)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("us:card:"))
async def user_card(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    target = await _target(callback, session)
    if target is not None:
        await _show_card(callback, target, settings)


@router.callback_query(F.data.startswith("us:role:"))
async def change_role(
    callback: CallbackQuery, session: AsyncSession, settings: Settings, bot: Bot
) -> None:
    target = await _target(callback, session)
    if target is None:
        return
    if _is_env_admin(target, settings):
        await callback.answer(texts.ENV_ADMIN_LOCKED, show_alert=True)
        return
    await users.set_role(session, target, Role(callback.data.split(":")[3]))
    await _show_card(callback, target, settings)
    await _notify(bot, target)


@router.callback_query(F.data.startswith("us:off:"))
async def deactivate(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    target = await _target(callback, session)
    if target is None:
        return
    if _is_env_admin(target, settings):
        await callback.answer(texts.ENV_ADMIN_LOCKED, show_alert=True)
        return
    await users.set_active(session, target, False)
    await _show_card(callback, target, settings)


# --- recommended load table --------------------------------------------------
class NormInput(StatesGroup):
    row = State()


async def _show_norms(target: Message, session: AsyncSession, boiler_id: int, edit: bool) -> None:
    boiler = await registry.get_boiler(session, boiler_id)
    send = target.edit_text if edit else target.answer
    if boiler is None:
        await send(texts.BOILER_NOT_FOUND)
        return
    rows = await norms.list_for_boiler(session, boiler_id)
    await send(texts.norms_table(boiler, rows), reply_markup=kb.norms_table(boiler, rows))


@router.callback_query(F.data == "nm:list")
async def norms_boilers(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await callback.message.edit_text(
        texts.NORMS_MENU, reply_markup=kb.norms_boilers(await registry.list_boilers(session))
    )
    await callback.answer()


@router.callback_query(F.data.startswith("nm:b:"))
async def norms_for_boiler(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await _show_norms(callback.message, session, int(callback.data.split(":")[2]), edit=True)
    await callback.answer()


@router.callback_query(F.data.startswith("nm:add:"))
async def norm_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(NormInput.row)
    await state.update_data(boiler_id=int(callback.data.split(":")[2]))
    await callback.message.answer(texts.ASK_NORM)
    await callback.answer()


@router.message(StateFilter(NormInput.row), PLAIN_TEXT)
async def norm_entered(message: Message, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    try:
        temp_from, temp_to, kg_min, kg_max = norms.parse_row(message.text)
        await norms.add(session, data["boiler_id"], temp_from, temp_to, kg_min, kg_max)
    except norms.NormError as error:
        await message.answer(
            {
                norms.NormError.RANGE: texts.BAD_NORM_RANGE,
                norms.NormError.OVERLAP: texts.NORM_OVERLAP,
            }.get(error.reason, texts.BAD_NORM_FORMAT)
        )
        return
    await state.clear()
    await _show_norms(message, session, data["boiler_id"], edit=False)


async def _norm(callback: CallbackQuery, session: AsyncSession):
    norm = await norms.get(session, int(callback.data.split(":")[2]))
    if norm is None:
        await callback.answer(texts.NORM_NOT_FOUND, show_alert=True)
    return norm


@router.callback_query(F.data.startswith("nm:del:"))
async def norm_delete_ask(callback: CallbackQuery, session: AsyncSession) -> None:
    """Tapping a row only asks; the row is removed after an explicit confirmation."""
    norm = await _norm(callback, session)
    if norm is None:
        return
    boiler = await registry.get_boiler(session, norm.boiler_id)
    await callback.message.edit_text(
        texts.confirm_norm_delete(boiler, norm), reply_markup=kb.norm_confirm_delete(norm)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("nm:dd:"))
async def norm_delete(callback: CallbackQuery, session: AsyncSession) -> None:
    norm = await _norm(callback, session)
    if norm is None:
        return
    boiler_id = norm.boiler_id
    await norms.delete(session, norm)
    await _show_norms(callback.message, session, boiler_id, edit=True)
    await callback.answer()
