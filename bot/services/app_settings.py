"""Switches stored in the database and changed by the administrator in the bot."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AppSetting

OPEN_ACCESS = "open_access"


async def get_bool(session: AsyncSession, key: str, default: bool) -> bool:
    """The stored value, or the default while the switch has never been touched."""
    row = await session.get(AppSetting, key)
    return default if row is None else row.value == "1"


async def set_bool(session: AsyncSession, key: str, value: bool) -> None:
    row = await session.get(AppSetting, key)
    if row is None:
        session.add(AppSetting(key=key, value="1" if value else "0"))
    else:
        row.value = "1" if value else "0"
    await session.commit()
