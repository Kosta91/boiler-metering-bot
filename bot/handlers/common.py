"""Start/help/cancel, self-registration by phone number and fallbacks."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove
from sqlalchemy.ext.asyncio import AsyncSession

from .. import keyboards as kb
from .. import texts
from ..models import User
from ..services import registry, users

router = Router(name="common")


async def _deny(message: Message) -> None:
    await message.answer(texts.no_access(message.from_user.id), reply_markup=kb.share_phone())


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, user: User | None) -> None:
    await state.clear()
    if user is None:
        await _deny(message)
        return
    await message.answer(texts.welcome(user), reply_markup=kb.main_menu(user.role))


@router.message(Command("id"))
async def cmd_id(message: Message) -> None:
    await message.answer(texts.YOUR_ID.format(tg_id=message.from_user.id))


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, user: User | None) -> None:
    await state.clear()
    markup = kb.main_menu(user.role) if user else ReplyKeyboardRemove()
    await message.answer(texts.CANCELLED, reply_markup=markup)


@router.message(Command("help"))
@router.message(F.text == texts.BTN_HELP)
async def cmd_help(
    message: Message, state: FSMContext, session: AsyncSession, user: User | None
) -> None:
    await state.clear()
    if user is None:
        await _deny(message)
        return
    boilers = [boiler.code for boiler in await registry.list_boilers(session)]
    await message.answer(texts.help_text(user.role, boilers), reply_markup=kb.main_menu(user.role))


@router.message(F.contact)
async def own_contact(message: Message, session: AsyncSession, user: User | None) -> None:
    """A person shares their own phone number to get the access assigned to it."""
    contact = message.contact
    if user is not None:
        phone = users.normalize_phone(contact.phone_number)
        own = contact.user_id == message.from_user.id
        if own and phone and await users.claim_pending(session, user, phone):
            await message.answer(texts.ACCESS_GRANTED)
            await message.answer(texts.welcome(user), reply_markup=kb.main_menu(user.role))
        else:
            await message.answer(texts.UNKNOWN, reply_markup=kb.main_menu(user.role))
        return
    if contact.user_id != message.from_user.id:
        await message.answer(texts.FOREIGN_CONTACT, reply_markup=kb.share_phone())
        return
    phone = users.normalize_phone(contact.phone_number)
    bound = None
    if phone:
        bound = await users.bind_by_phone(
            session,
            tg_id=message.from_user.id,
            phone=phone,
            full_name=message.from_user.full_name,
            username=message.from_user.username,
        )
    if bound is None:
        await message.answer(texts.PHONE_NOT_FOUND.format(tg_id=message.from_user.id))
        return
    await message.answer(texts.ACCESS_GRANTED)
    await message.answer(texts.welcome(bound), reply_markup=kb.main_menu(bound.role))


@router.message()
async def fallback_message(message: Message, user: User | None) -> None:
    if user is None:
        await _deny(message)
        return
    await message.answer(texts.UNKNOWN, reply_markup=kb.main_menu(user.role))


@router.callback_query()
async def fallback_callback(callback: CallbackQuery) -> None:
    await callback.answer(texts.FORBIDDEN, show_alert=True)
