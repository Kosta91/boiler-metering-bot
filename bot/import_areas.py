"""CLI: python -m bot.import_areas data/premises.xlsx (or .csv)"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from .config import load_settings
from .db import init_db, make_engine, upgrade_data
from .services import premises


async def main(path: str) -> None:
    raw = Path(path).read_bytes()
    if premises.is_xlsx(raw):
        rows = premises.parse_xlsx(raw)
    else:
        rows = premises.parse_csv(raw.decode("utf-8-sig"))
    settings = load_settings(require_token=False)
    engine, sessionmaker = make_engine(settings.database_url)
    await init_db(engine)
    async with sessionmaker() as session:
        await upgrade_data(session)
        result = await premises.apply_table(session, rows)
    await engine.dispose()
    print(f"Imported premises: {result.premises}, house totals: {result.house_totals}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m bot.import_areas <file.xlsx|file.csv>")
    asyncio.run(main(sys.argv[1]))
