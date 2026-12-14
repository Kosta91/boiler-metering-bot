"""Runtime configuration read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Settings:
    bot_token: str
    admins: frozenset[int]
    database_url: str
    tz: ZoneInfo
    weather_lat: float
    weather_lon: float
    max_load_kg: Decimal
    # Initial value of the "open access" switch; the admin can flip it in the bot
    open_access: bool


def parse_admins(raw: str) -> frozenset[int]:
    """Parse a ';'-separated list of Telegram user ids."""
    ids = set()
    for part in raw.split(";"):
        part = part.strip()
        if not part:
            continue
        if not part.lstrip("-").isdigit():
            raise ValueError(f"ADMINS contains a non-numeric id: {part!r}")
        ids.add(int(part))
    return frozenset(ids)


def build_database_url(env: dict[str, str]) -> str:
    if env.get("DATABASE_URL"):
        return env["DATABASE_URL"]
    return "postgresql+asyncpg://{user}:{password}@{host}:{port}/{db}".format(
        user=env.get("POSTGRES_USER", "boiler"),
        password=env.get("POSTGRES_PASSWORD", ""),
        host=env.get("POSTGRES_HOST", "db"),
        port=env.get("POSTGRES_PORT", "5432"),
        db=env.get("POSTGRES_DB", "boiler"),
    )


def load_settings(env: dict[str, str] | None = None, *, require_token: bool = True) -> Settings:
    env = dict(os.environ) if env is None else env
    token = env.get("BOT_TOKEN", "").strip()
    if require_token and not token:
        raise RuntimeError("BOT_TOKEN is not set")
    return Settings(
        bot_token=token,
        admins=parse_admins(env.get("ADMINS", "")),
        database_url=build_database_url(env),
        tz=ZoneInfo(env.get("BOT_TZ", "Europe/Kyiv")),
        weather_lat=float(env.get("WEATHER_LAT", "50.4501")),
        weather_lon=float(env.get("WEATHER_LON", "30.5234")),
        max_load_kg=Decimal(env.get("MAX_LOAD_KG", "100")),
        open_access=env.get("OPEN_ACCESS", "true").strip().lower() in ("1", "true", "yes", "on"),
    )
