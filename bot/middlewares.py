"""Dispatcher middlewares: DB session per update and user resolution."""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .services import app_settings, users


class DbSessionMiddleware(BaseMiddleware):
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        async with self._sessionmaker() as session:
            data["session"] = session
            return await handler(event, data)


class AuthMiddleware(BaseMiddleware):
    """Puts the registered user (or None) into handler data as "user".

    Administrators listed in the environment are created on first contact and
    always keep the admin role. With open access switched on, an unknown person
    is registered with the read-only role on their first update.
    """

    def __init__(self, admins: frozenset[int], open_access_default: bool = False) -> None:
        self._admins = admins
        self._open_access_default = open_access_default

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user = data.get("event_from_user")
        user = None
        if tg_user is not None and not tg_user.is_bot:
            session: AsyncSession = data["session"]
            if tg_user.id in self._admins:
                user = await users.ensure_admin(
                    session, tg_user.id, tg_user.full_name, tg_user.username
                )
            else:
                user = await users.get_by_tg_id(session, tg_user.id)
                if user is not None and not user.is_active:
                    user = None
                elif user is None and await app_settings.get_bool(
                    session, app_settings.OPEN_ACCESS, self._open_access_default
                ):
                    user = await users.register_open(
                        session, tg_user.id, tg_user.full_name, tg_user.username
                    )
                if user is not None:
                    await users.sync_profile(session, user, tg_user.full_name, tg_user.username)
        data["user"] = user
        return await handler(event, data)
