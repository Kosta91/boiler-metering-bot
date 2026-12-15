"""Entry point: python -m bot"""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from . import alerts, health, texts
from .config import Settings, load_settings
from .db import init_db, make_engine, upgrade_data
from .handlers import build_router
from .middlewares import AuthMiddleware, DbSessionMiddleware, MenuRefreshMiddleware
from .weather import WeatherClient


def bot_defaults() -> DefaultBotProperties:
    """HTML formatting; no link previews (messages contain links to profiles)."""
    return DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True)


def build_dispatcher(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    weather: WeatherClient,
) -> Dispatcher:
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher["settings"] = settings
    dispatcher["weather"] = weather
    dispatcher.update.outer_middleware(DbSessionMiddleware(sessionmaker))
    dispatcher.update.outer_middleware(AuthMiddleware(settings.admins, settings.open_access))
    dispatcher.message.middleware(MenuRefreshMiddleware())
    dispatcher.include_router(build_router())
    return dispatcher


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # From here on a hang is noticed by the container health check
    health.write_beat(health.HEARTBEAT_FILE, health.STARTING)
    settings = load_settings()
    engine, sessionmaker = make_engine(settings.database_url)
    await init_db(engine)
    async with sessionmaker() as session:
        await upgrade_data(session)

    bot = Bot(settings.bot_token, default=bot_defaults())
    dispatcher = build_dispatcher(
        settings, sessionmaker, WeatherClient(settings.weather_lat, settings.weather_lon)
    )
    await bot.set_my_commands(
        [BotCommand(command=name, description=text) for name, text in texts.BOT_COMMANDS.items()]
    )
    beats = asyncio.create_task(health.heartbeat(bot, sessionmaker))
    watch = asyncio.create_task(alerts.watch_free_slots(bot, sessionmaker, settings.tz))
    try:
        await dispatcher.start_polling(bot)
    finally:
        beats.cancel()
        watch.cancel()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
