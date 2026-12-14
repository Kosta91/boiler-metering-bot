"""Liveness of the bot process, for the container health check.

The running bot proves it is alive by rewriting a heartbeat file after every
successful probe of the database and of the Telegram API. The health check
(``python -m bot.health``) reads that file: a fresh "ready" beat is healthy, a
missing or "starting" one is not yet. A beat that went stale means the bot
hangs or has lost its dependencies for good; the check then kills the process,
the container exits and the restart policy of Docker starts it again. (Docker
itself never restarts a container merely for being unhealthy.)
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aiogram import Bot
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = logging.getLogger(__name__)

HEARTBEAT_FILE = Path(os.environ.get("HEARTBEAT_FILE", "/tmp/bot-heartbeat"))
BEAT_INTERVAL = 30  # seconds between probes
PROBE_TIMEOUT = 20  # seconds one probe may take
STALE_AFTER = 180  # seconds without a beat before the process is killed

READY = "ready"
STARTING = "starting"


def write_beat(path: Path, state: str) -> None:
    """Atomically record "this process is alive now" together with its state."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(f"{os.getpid()}\n{state}\n")
    tmp.replace(path)


async def _probe(bot: Bot, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    from sqlalchemy import text

    async with sessionmaker() as session:
        await session.execute(text("SELECT 1"))
    await bot.get_me()


async def heartbeat(
    bot: Bot,
    sessionmaker: async_sessionmaker[AsyncSession],
    path: Path = HEARTBEAT_FILE,
    interval: float = BEAT_INTERVAL,
) -> None:
    """Beat for as long as the event loop, the database and Telegram respond."""
    while True:
        try:
            await asyncio.wait_for(_probe(bot, sessionmaker), PROBE_TIMEOUT)
            write_beat(path, READY)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - any failure just skips the beat
            log.warning("Health probe failed: %r", exc)
        await asyncio.sleep(interval)


def check(path: Path, now: float, stale_after: float = STALE_AFTER) -> tuple[bool, int | None]:
    """Return (healthy, pid to kill or None) for the heartbeat file."""
    try:
        age = now - path.stat().st_mtime
        pid_line, state = path.read_text().split()[:2]
        pid = int(pid_line)
    except (OSError, ValueError):
        return False, None
    if age > stale_after:
        return False, pid
    return state == READY, None


def main() -> int:
    healthy, pid = check(HEARTBEAT_FILE, time.time())
    if pid is not None and pid > 1:
        print(f"Heartbeat is stale: killing the bot process {pid}", file=sys.stderr)
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError as exc:
            print(f"Could not kill {pid}: {exc}", file=sys.stderr)
    return 0 if healthy else 1


if __name__ == "__main__":
    sys.exit(main())
