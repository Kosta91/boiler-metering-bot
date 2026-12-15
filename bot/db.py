"""Engine/session factory and schema bootstrap.

Boilers and houses are not seeded: an administrator creates them in the bot.
"""

from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from .models import Base, Boiler, House
from .parsing import normalize_code

# Idempotent statements that bring databases created by earlier versions up to
# the current schema (create_all only creates missing tables).
_UPGRADES = (
    "ALTER TABLE boilers ADD COLUMN IF NOT EXISTS is_active boolean NOT NULL DEFAULT true",
    "ALTER TABLE houses ALTER COLUMN boiler_id DROP NOT NULL",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS username varchar(64)",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS menu_hash varchar(16)",
    "ALTER TABLE boilers ADD COLUMN IF NOT EXISTS tended_with_id integer REFERENCES boilers (id)",
)


def make_engine(url: str) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(url, pool_pre_ping=True)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def init_db(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        for statement in _UPGRADES:
            await conn.execute(text(statement))


async def upgrade_data(session: AsyncSession) -> None:
    """Rewrite boiler/house names stored by earlier versions in canonical form.

    Early versions stored Latin codes ("2A"); names are now kept as normalized
    by parsing.normalize_code ("2А" with a Cyrillic letter).
    """
    for model in (Boiler, House):
        for row in (await session.scalars(select(model))).all():
            canonical = normalize_code(row.code)
            if canonical and canonical != row.code:
                row.code = canonical
    await session.commit()
