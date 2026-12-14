"""Custom filters."""

from __future__ import annotations

from aiogram import F
from aiogram.filters import Filter
from aiogram.types import TelegramObject

from . import texts
from .models import Role, User

# Free-text input that is neither a main menu button nor a command
PLAIN_TEXT = F.text & ~F.text.in_(texts.MENU_BUTTONS) & ~F.text.startswith("/")


class RoleFilter(Filter):
    """Passes registered users having one of the roles; admins always pass."""

    def __init__(self, *roles: Role) -> None:
        self._roles = {Role.ADMIN.value, *(r.value for r in roles)}

    async def __call__(self, event: TelegramObject, user: User | None = None) -> bool:
        return user is not None and user.role in self._roles


ANY_ROLE = (Role.ACCOUNTANT, Role.STOKER, Role.USER)
