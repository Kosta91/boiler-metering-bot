"""Integration harness: real PostgreSQL, fake Telegram transport."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

import pytest
import pytest_asyncio
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetChat, GetFile, TelegramMethod
from aiogram.types import Chat, ChatFullInfo, File, Message, Update

from bot.__main__ import bot_defaults, build_dispatcher
from bot.config import load_settings
from bot.db import make_engine
from bot.models import Base
from bot.services import registry

ADMIN_ID = 1000
DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


class FakeSession(BaseSession):
    """Records outgoing API calls instead of talking to Telegram."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[TelegramMethod] = []
        self.file_content = b""
        # Telegram id -> profile name of people the bot may look up (getChat)
        self.profiles: dict[int, str] = {}
        self.profile_usernames: dict[int, str] = {}

    async def close(self) -> None:
        pass

    async def make_request(self, bot: Bot, method: TelegramMethod, timeout: int | None = None) -> Any:
        self.calls.append(method)
        name = type(method).__name__
        if name in ("SendMessage", "EditMessageText", "SendDocument"):
            return Message(
                message_id=len(self.calls),
                date=datetime.now(timezone.utc),
                chat=Chat(id=int(method.chat_id), type="private"),
                text=getattr(method, "text", None),
            )
        if isinstance(method, GetChat):
            name = self.profiles.get(int(method.chat_id))
            if name is None:
                raise TelegramBadRequest(method=method, message="Bad Request: chat not found")
            return ChatFullInfo(
                id=int(method.chat_id), type="private", first_name=name,
                username=self.profile_usernames.get(int(method.chat_id)),
                accent_color_id=0, max_reaction_count=0,
            )
        if isinstance(method, GetFile):
            return File(file_id=method.file_id, file_unique_id="u", file_path="areas.csv")
        return True

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        yield self.file_content


class FakeWeather:
    def __init__(self) -> None:
        self.temp: float | None = -3.5

    async def current_temp(self) -> float | None:
        return self.temp


class Client:
    """Feeds updates into the dispatcher on behalf of Telegram users."""

    def __init__(self, dispatcher, bot: Bot, transport: FakeSession, weather: FakeWeather) -> None:
        self.dispatcher = dispatcher
        self.bot = bot
        self.transport = transport
        self.weather = weather
        self._seq = 0
        # Telegram id -> own profile name (defaults to "User<id>") and @username
        self.names: dict[int, str] = {}
        self.usernames: dict[int, str] = {}

    def _from(self, uid: int) -> dict:
        sender = {"id": uid, "is_bot": False, "first_name": self.names.get(uid, f"User{uid}")}
        if uid in self.usernames:
            sender["username"] = self.usernames[uid]
        return sender

    def _message(self, uid: int, **extra) -> dict:
        self._seq += 1
        return {
            "message_id": self._seq,
            "date": int(datetime.now(timezone.utc).timestamp()),
            "chat": {"id": uid, "type": "private"},
            "from": self._from(uid),
            **extra,
        }

    async def _feed(self, payload: dict) -> list[TelegramMethod]:
        self._seq += 1
        self.transport.calls.clear()
        update = Update.model_validate({"update_id": self._seq, **payload}, context={"bot": self.bot})
        await self.dispatcher.feed_update(self.bot, update)
        return list(self.transport.calls)

    async def text(self, uid: int, text: str) -> list[TelegramMethod]:
        return await self._feed({"message": self._message(uid, text=text)})

    async def contact(self, uid: int, phone: str, contact_uid: int | None, name: str = "New") -> list:
        contact = {"phone_number": phone, "first_name": name}
        if contact_uid is not None:
            contact["user_id"] = contact_uid
        return await self._feed({"message": self._message(uid, contact=contact)})

    async def document(self, uid: int, content: bytes) -> list[TelegramMethod]:
        self.transport.file_content = content
        doc = {"file_id": "f1", "file_unique_id": "u1", "file_name": "areas.csv", "file_size": len(content)}
        return await self._feed({"message": self._message(uid, document=doc)})

    async def click(self, uid: int, data: str) -> list[TelegramMethod]:
        return await self._feed(
            {
                "callback_query": {
                    "id": str(self._seq),
                    "from": self._from(uid),
                    "chat_instance": "ci",
                    "data": data,
                    "message": self._message(uid, text="menu"),
                }
            }
        )


def texts_of(calls: list[TelegramMethod]) -> str:
    """All text the bot produced for one update (messages and callback alerts)."""
    return "\n".join(str(c.text) for c in calls if getattr(c, "text", None))


def buttons_of(calls: list[TelegramMethod]) -> list[tuple[str, str]]:
    result = []
    for call in calls:
        markup = getattr(call, "reply_markup", None)
        for row in getattr(markup, "inline_keyboard", None) or []:
            result += [(b.text, b.callback_data) for b in row]
    return result


def menu_of(calls: list[TelegramMethod]) -> list[str]:
    result = []
    for call in calls:
        markup = getattr(call, "reply_markup", None)
        for row in getattr(markup, "keyboard", None) or []:
            result += [b.text for b in row]
    return result


# The customer's set-up: boiler -> houses it heats. Created through the same
# service the management menu uses. Tests marked "empty_db" start without it.
REGISTRY = {"2а": ("2а", "2б"), "4": ("4",), "4б": ("4б",)}


@pytest_asyncio.fixture
async def sessionmaker(request):
    if not DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not set")
    engine, maker = make_engine(DATABASE_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    if request.node.get_closest_marker("empty_db") is None:
        async with maker() as session:
            for boiler_name, house_names in REGISTRY.items():
                boiler = await registry.create_boiler(session, boiler_name)
                for house_name in house_names:
                    house = await registry.create_house(session, house_name)
                    await registry.set_house_boiler(session, house, boiler.id)
    yield maker
    await engine.dispose()


@pytest_asyncio.fixture
async def client(sessionmaker):
    settings = load_settings(
        {
            "BOT_TOKEN": "42:TEST",
            "ADMINS": str(ADMIN_ID),
            "DATABASE_URL": DATABASE_URL,
            # Most scenarios test the closed mode; open access has its own test
            "OPEN_ACCESS": "false",
        }
    )
    transport = FakeSession()
    weather = FakeWeather()
    bot = Bot(settings.bot_token, session=transport, default=bot_defaults())
    dispatcher = build_dispatcher(settings, sessionmaker, weather)
    yield Client(dispatcher, bot, transport, weather)
    # Feature routers are module-level singletons: detach them so that the next
    # test can attach them to a fresh dispatcher.
    for root in dispatcher.sub_routers:
        for router in root.sub_routers:
            router._parent_router = None
        root.sub_routers.clear()
