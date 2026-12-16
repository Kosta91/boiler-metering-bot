"""End-to-end flows through the dispatcher against a real PostgreSQL."""

from __future__ import annotations

import io
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from openpyxl import load_workbook
import pytest
from sqlalchemy import select

from bot import keyboards as kb
from bot import texts
from bot.config import load_settings
from bot.models import (
    Boiler, House, Load, LoadEdit, LoadNorm, Premise, Role, ShiftBooking, StockDelivery, User,
)
from bot.alerts import warn_free_slots
from bot.services import schedule

from .conftest import ADMIN_ID, buttons_of, menu_of, texts_of

KYIV = ZoneInfo("Europe/Kyiv")
STOKER, ACCOUNTANT, VIEWER, STRANGER = 2001, 2002, 2003, 2999


async def _add(client, uid: int, role: Role, phone: str = "+380500000000") -> None:
    await client.contact(ADMIN_ID, phone, uid, name=f"U{uid}")
    await client.click(ADMIN_ID, f"us:new:{role.value}")


async def _all(sessionmaker, model):
    async with sessionmaker() as session:
        return list((await session.scalars(select(model).order_by(model.id))).all())


def _data(calls) -> list[str]:
    return [data for _, data in buttons_of(calls)]


async def test_access_and_menus(client, sessionmaker):
    # Unknown people get no menu and no data
    calls = await client.text(STRANGER, "/start")
    assert str(STRANGER) in texts_of(calls)
    assert menu_of(calls) == [texts.BTN_SHARE_PHONE]
    assert texts.BTN_ACCOUNT not in menu_of(await client.text(STRANGER, "2a-40"))
    assert texts.FORBIDDEN in texts_of(await client.click(STRANGER, "st:p:today"))
    assert await _all(sessionmaker, Load) == []

    # The env admin is created on first contact and sees everything
    assert set(menu_of(await client.text(ADMIN_ID, "/start"))) == set(texts.MENU_BUTTONS - texts.RETIRED_BUTTONS)

    await _add(client, STOKER, Role.STOKER, "+380501111111")
    await _add(client, ACCOUNTANT, Role.ACCOUNTANT, "+380502222222")
    await _add(client, VIEWER, Role.USER, "+380503333333")

    assert set(menu_of(await client.text(STOKER, "/start"))) == {
        texts.BTN_LOAD, texts.BTN_FIX, texts.BTN_JOURNAL, texts.BTN_SCHEDULE, texts.BTN_ACCOUNT, texts.BTN_NORMS, texts.BTN_HELP
    }
    assert set(menu_of(await client.text(ACCOUNTANT, "/start"))) == {
        texts.BTN_JOURNAL, texts.BTN_ACCOUNT, texts.BTN_MANAGE, texts.BTN_NORMS, texts.BTN_HELP
    }
    assert set(menu_of(await client.text(VIEWER, "/start"))) == {texts.BTN_JOURNAL, texts.BTN_ACCOUNT, texts.BTN_NORMS, texts.BTN_HELP}

    # The daily journal is available to every role, even on an empty day
    for uid in (STOKER, ACCOUNTANT, VIEWER, ADMIN_ID):
        assert texts_of(await client.text(uid, texts.BTN_JOURNAL)) == texts.JOURNAL_DAY_EMPTY
    assert texts.BTN_JOURNAL not in menu_of(await client.text(STRANGER, texts.BTN_JOURNAL))

    # Norms are readable by every role (editing stays with the admin)
    for uid in (STOKER, ACCOUNTANT, VIEWER, ADMIN_ID):
        assert texts_of(await client.text(uid, texts.BTN_NORMS)) == texts.NORMS_EMPTY
    assert texts.NORMS_EMPTY not in texts_of(await client.text(STRANGER, texts.BTN_NORMS))

    # Every role can view the consumption summary
    for uid in (STOKER, ACCOUNTANT, VIEWER, ADMIN_ID):
        assert buttons_of(await client.click(uid, "acc:stats"))
        summary = texts_of(await client.click(uid, "st:s:today:all"))
        assert "Котёл 2А: " in summary and "дома" not in summary.lower() and "2Б" not in summary
        assert texts_of(await client.text(uid, "/help"))

    # Role boundaries
    assert texts.UNKNOWN in texts_of(await client.text(VIEWER, "2a-40"))
    assert texts.UNKNOWN in texts_of(await client.text(ACCOUNTANT, "2a-40"))
    assert texts.FORBIDDEN in texts_of(await client.click(STOKER, "acc:reports"))
    assert texts.FORBIDDEN in texts_of(await client.click(STOKER, "pr:houses"))
    for uid in (STOKER, VIEWER):
        assert texts.UNKNOWN in texts_of(await client.text(uid, texts.BTN_MANAGE))
    # The accounting menu: statistics and stock for everybody, reports for accountants
    for uid in (STOKER, VIEWER):
        assert _data(await client.text(uid, texts.BTN_ACCOUNT)) == ["acc:stats", "acc:stock"]
    assert _data(await client.text(ACCOUNTANT, texts.BTN_ACCOUNT)) == ["acc:stats", "acc:stock", "acc:reports"]
    # An accountant's management menu holds premises only
    assert _data(await client.text(ACCOUNTANT, texts.BTN_MANAGE)) == ["pr:houses"]
    assert _data(await client.click(ACCOUNTANT, "mg:menu")) == ["pr:houses"]
    # Labels of buttons that left the main menu are not taken for a load
    for label in texts.RETIRED_BUTTONS:
        assert texts.UNKNOWN in texts_of(await client.text(STOKER, label))
    for uid, data in (
        (VIEWER, "ld:b:1"), (VIEWER, "ld:ok:1:40"), (VIEWER, "ac:journal"), (STOKER, "ac:month:0"),
        (STOKER, "pr:h:1:0"), (VIEWER, "pr:add:1"), (ACCOUNTANT, "us:list"), (ACCOUNTANT, "mg:open"), (STOKER, "mg:menu"), (ACCOUNTANT, "mg:boilers"),
        (STOKER, "bl:add"), (ACCOUNTANT, "bl:dd:1"), (ACCOUNTANT, "hs:add"), (STOKER, "hs:dd:1"),
        (STOKER, "us:role:1:admin"), (ACCOUNTANT, "nm:b:1"), (STOKER, "nm:add:1"),
        (VIEWER, "gr:grid"), (ACCOUNTANT, "gr:s:1:2030010100"), (STOKER, "bl:sw:3:2"),
    ):
        assert texts.FORBIDDEN in texts_of(await client.click(uid, data))
    assert await _all(sessionmaker, Load) == []
    assert await _all(sessionmaker, Premise) == []


async def test_stoker_loads_and_corrections(client, sessionmaker):
    await _add(client, STOKER, Role.STOKER)

    reply = texts_of(await client.text(STOKER, "2А-90"))
    assert "90" in reply and "−3.5" in reply
    client.weather.temp = None
    await client.text(STOKER, "2a-35,5")
    await client.text(STOKER, "4-30")

    loads = await _all(sessionmaker, Load)
    assert [(l.boiler.code, l.kg, l.temp_c) for l in loads] == [
        ("2А", Decimal("90.0"), Decimal("-3.5")),
        ("2А", Decimal("35.5"), None),
        ("4", Decimal("30.0"), None),
    ]
    assert all(l.loaded_at is not None for l in loads)

    # There is no boiler 2B: the message is rejected, not redirected to 2A
    for text in ("2б-40", "2Б-40", "2b-40"):
        reply = texts_of(await client.text(STOKER, text))
        assert "❌" in reply and "2А, 4, 4Б" in reply
    # Other unparseable input and the 100 kg limit
    for bad in ("hello", "9-40", "4-0", "4-101", "2а-400"):
        assert "❌" in texts_of(await client.text(STOKER, bad))
    assert "✅" in texts_of(await client.text(STOKER, "4б-100"))
    assert len(await _all(sessionmaker, Load)) == 4

    # Menu path: exactly the three boilers, then type the weight
    boilers = buttons_of(await client.text(STOKER, texts.BTN_LOAD))
    assert _data(boilers and await client.text(STOKER, texts.BTN_LOAD)) == ["ld:b:1", "ld:b:2", "ld:b:3"]
    await client.click(STOKER, "ld:b:3")
    assert "❌" in texts_of(await client.text(STOKER, "abc"))
    assert "❌" in texts_of(await client.text(STOKER, "150"))
    await client.text(STOKER, "25")
    assert (await _all(sessionmaker, Load))[-1].boiler.code == "4Б"

    # Fix the 90 kg typo
    listed = buttons_of(await client.text(STOKER, texts.BTN_FIX))
    assert len(listed) == 5
    first_id = loads[0].id
    await client.click(STOKER, f"ld:e:{first_id}")
    assert "❌" in texts_of(await client.text(STOKER, "400"))  # the limit applies to edits too
    assert "90" in texts_of(await client.text(STOKER, "40"))
    # Delete another one
    await client.click(STOKER, f"ld:d:{loads[2].id}")
    await client.click(STOKER, f"ld:dd:{loads[2].id}")

    loads = await _all(sessionmaker, Load)
    assert loads[0].kg == Decimal("40.0") and loads[2].is_deleted
    edits = await _all(sessionmaker, LoadEdit)
    assert [(e.load_id, e.action, e.old_kg, e.new_kg) for e in edits] == [
        (first_id, "edit", Decimal("90.0"), Decimal("40.0")),
        (loads[2].id, "delete", Decimal("30.0"), None),
    ]
    assert edits[0].editor.tg_id == STOKER

    # Deleted loads disappear from statistics, edits are reflected
    summary = texts_of(await client.click(STOKER, "st:s:today:all"))
    assert "75.5" in summary and "200.5" in summary  # boiler 2A total and grand total
    assert "35.5" in texts_of(await client.click(STOKER, "st:s:today:1"))

    # A stoker cannot touch somebody else's record, an admin can
    await client.text(ADMIN_ID, "4-10")
    foreign = (await _all(sessionmaker, Load))[-1]
    assert texts.FORBIDDEN in texts_of(await client.click(STOKER, f"ld:e:{foreign.id}"))
    await client.click(ADMIN_ID, f"ld:e:{first_id}")
    await client.text(ADMIN_ID, "45")
    assert (await _all(sessionmaker, Load))[0].kg == Decimal("45.0")

    # Today's journal: one plain message for any role, deleted loads excluded
    await _add(client, VIEWER, Role.USER, "+380503333333")
    await client.text(VIEWER, "/start")
    for uid in (VIEWER, STOKER, ADMIN_ID):
        calls = await client.text(uid, texts.BTN_JOURNAL)
        assert [type(c).__name__ for c in calls] == ["SendMessage"]
        stoker, admin = (f'<a href="tg://user?id={uid}">User{uid}</a>' for uid in (STOKER, ADMIN_ID))
        assert re.sub(r"\d\d:\d\d", "HH:MM", texts_of(calls)) == (
            f"Котел 2а:\nHH:MM - 45кг ({stoker})\nHH:MM - 35.5кг ({stoker})\n\n"
            f"Котел 4:\nHH:MM - 10кг ({admin})\n\n"
            f"Котел 4б:\nHH:MM - 100кг ({stoker})\nHH:MM - 25кг ({stoker})"
        )

    journal = texts_of(await client.click(ADMIN_ID, "ac:journal"))
    assert "90" in journal and "45" in journal


async def test_load_norms(client, sessionmaker):
    await _add(client, STOKER, Role.STOKER)
    client.weather.temp = -7.0

    # Empty table: nothing is checked
    assert "✅" in texts_of(await client.text(STOKER, "2а-100"))

    # The admin fills the table for boiler 2A (id 1)
    assert _data(await client.click(ADMIN_ID, "nm:list")) == ["nm:b:1", "nm:b:2", "nm:b:3", "mg:menu"]
    await client.click(ADMIN_ID, "nm:add:1")
    assert texts.BAD_NORM_FORMAT in texts_of(await client.text(ADMIN_ID, "cold 30"))
    assert texts.BAD_NORM_RANGE in texts_of(await client.text(ADMIN_ID, "-5 -10 30 40"))
    assert "30–40" in texts_of(await client.text(ADMIN_ID, "-10 -5 30 40"))
    await client.click(ADMIN_ID, "nm:add:1")
    assert texts.NORM_OVERLAP in texts_of(await client.text(ADMIN_ID, "-6 0 20 30"))
    assert "20–30" in texts_of(await client.text(ADMIN_ID, "-5 * 20 30"))
    rows = await _all(sessionmaker, LoadNorm)
    assert [(n.boiler_id, n.temp_from, n.temp_to, n.kg_min, n.kg_max) for n in rows] == [
        (1, Decimal("-10.0"), Decimal("-5.0"), Decimal("30.0"), Decimal("40.0")),
        (1, Decimal("-5.0"), None, Decimal("20.0"), Decimal("30.0")),
    ]
    before = len(await _all(sessionmaker, Load))

    # Everybody can read the table; boilers without norms are not listed
    await client.click(ADMIN_ID, "nm:add:3")
    await client.text(ADMIN_ID, "* * 20 20")
    await _add(client, VIEWER, Role.USER, "+380503333333")
    await client.text(VIEWER, "/start")
    for uid in (VIEWER, STOKER, ADMIN_ID):
        # At -7 the first row of 2A applies; the "any temperature" row always does
        assert texts_of(await client.text(uid, texts.BTN_NORMS)) == (
            "Сейчас на улице −7.0°C\n\n"
            "Котел 2а:\n<b>−10…−6°C - 30–40*кг ✅</b>\n−5°C и выше - 20–30*кг\n\n"
            "Котел 4б:\n<b>при любой температуре - 20кг ✅</b>\n\n"
            "* - ночная загрузка"
        )
    # The highlight follows the temperature; uncovered or unknown temperature highlights nothing
    client.weather.temp = -5.0
    shown = texts_of(await client.text(VIEWER, texts.BTN_NORMS))
    assert shown.startswith("Сейчас на улице −5.0°C\n\nКотел 2а:")
    assert "−10…−6°C - 30–40*кг\n<b>−5°C и выше - 20–30*кг ✅</b>" in shown
    client.weather.temp = -20.0
    assert texts_of(await client.text(VIEWER, texts.BTN_NORMS)).count("✅") == 1  # only the catch-all row of 4Б
    client.weather.temp = None
    shown = texts_of(await client.text(VIEWER, texts.BTN_NORMS))
    assert "✅" not in shown and shown.startswith("Не удалось получить температуру")
    client.weather.temp = -7.0
    assert texts.FORBIDDEN in texts_of(await client.click(VIEWER, "nm:add:1"))
    assert texts.FORBIDDEN in texts_of(await client.click(STOKER, f"nm:del:{rows[0].id}"))
    assert len(await _all(sessionmaker, LoadNorm)) == 3

    # Within the recommended range: saved at once
    assert "✅" in texts_of(await client.text(STOKER, "2а-35"))
    # Outside: the bot asks, nothing is stored until confirmed
    calls = await client.text(STOKER, "2а-80")
    assert "⚠" in texts_of(calls) and "30–40" in texts_of(calls)
    assert _data(calls) == ["ld:ok:1:80.0", "ld:no"]
    assert len(await _all(sessionmaker, Load)) == before + 1
    assert texts.LOAD_REJECTED in texts_of(await client.click(STOKER, "ld:no"))
    assert len(await _all(sessionmaker, Load)) == before + 1
    await client.text(STOKER, "2а-80")
    assert "✅" in texts_of(await client.click(STOKER, "ld:ok:1:80.0"))
    loads = await _all(sessionmaker, Load)
    assert len(loads) == before + 2 and loads[-1].kg == Decimal("80.0")
    # A forged confirmation cannot bypass the hard limit
    assert "❌" in texts_of(await client.click(STOKER, "ld:ok:1:999"))
    assert len(await _all(sessionmaker, Load)) == before + 2

    # The same check through the menu path
    await client.click(STOKER, "ld:b:1")
    assert _data(await client.text(STOKER, "10")) == ["ld:ok:1:10.0", "ld:no"]

    # Other boilers and uncovered temperatures are not checked
    assert "✅" in texts_of(await client.text(STOKER, "4-100"))
    client.weather.temp = -20.0
    assert "✅" in texts_of(await client.text(STOKER, "2а-100"))
    # The second range applies at -5 and above
    client.weather.temp = -5.0
    assert "20–30" in texts_of(await client.text(STOKER, "2а-35"))
    # No temperature, no check
    client.weather.temp = None
    assert "✅" in texts_of(await client.text(STOKER, "2а-100"))

    # Deleting a row switches the check off again
    client.weather.temp = -7.0
    # Tapping a row asks first; cancelling keeps it
    calls = await client.click(ADMIN_ID, f"nm:del:{rows[0].id}")
    assert "Удалить норму? Котёл 2А: −10…−6°C — 30–40 кг" in texts_of(calls)
    assert _data(calls) == [f"nm:dd:{rows[0].id}", "nm:b:1"]
    assert len(await _all(sessionmaker, LoadNorm)) == 3
    assert "30–40" in texts_of(await client.click(ADMIN_ID, "nm:b:1"))
    assert "⚠" in texts_of(await client.text(STOKER, "2а-100"))
    assert texts.FORBIDDEN in texts_of(await client.click(STOKER, f"nm:dd:{rows[0].id}"))
    await client.click(ADMIN_ID, f"nm:dd:{rows[0].id}")
    assert texts.NORM_NOT_FOUND in texts_of(await client.click(ADMIN_ID, f"nm:dd:{rows[0].id}"))
    assert len(await _all(sessionmaker, LoadNorm)) == 2
    assert "✅" in texts_of(await client.text(STOKER, "2а-100"))


async def test_custom_period_and_menu_escape(client, sessionmaker):
    await _add(client, STOKER, Role.STOKER)
    await client.text(STOKER, "4-30")

    await client.click(STOKER, "st:p:custom")
    assert "❌" in texts_of(await client.text(STOKER, "yesterday"))
    assert buttons_of(await client.text(STOKER, "01.01.2020-05.01.2020"))
    old = texts_of(await client.click(STOKER, "st:s:custom:all"))
    assert "01.01.2020" in old and "30" not in old.split("05.01.2020")[1]
    month = texts_of(await client.click(STOKER, "st:s:month:2"))
    assert "30" in month

    # A menu button pressed while the bot waits for input is not eaten as input
    await client.click(STOKER, "ld:b:1")
    assert buttons_of(await client.click(STOKER, "acc:stats"))
    await client.text(STOKER, "/cancel")
    assert len(await _all(sessionmaker, Load)) == 1


async def test_premises_management(client, sessionmaker):
    await _add(client, ACCOUNTANT, Role.ACCOUNTANT)
    houses = {h.code: h.id for h in await _all(sessionmaker, House)}
    h2a = houses["2А"]

    calls = await client.click(ACCOUNTANT, "pr:houses")
    assert sorted(_data(calls)) == sorted([f"pr:h:{i}:0" for i in houses.values()] + ["pr:export", "mg:menu"])

    # Add: name -> area -> residential flag
    await client.click(ACCOUNTANT, f"pr:add:{h2a}")
    assert texts.BAD_PREMISE_NAME in texts_of(await client.text(ACCOUNTANT, "x" * 65))
    await client.text(ACCOUNTANT, "  кв.  1 ")
    assert texts.BAD_PREMISE_AREA in texts_of(await client.text(ACCOUNTANT, "big"))
    assert _data(await client.text(ACCOUNTANT, "45,6")) == ["pr:new:1", "pr:new:0"]
    assert await _all(sessionmaker, Premise) == []
    assert "кв. 1" in texts_of(await client.click(ACCOUNTANT, "pr:new:1"))
    # A stale button does not create a second one
    assert texts.INPUT_EXPIRED in texts_of(await client.click(ACCOUNTANT, "pr:new:1"))

    # The admin adds a non-residential one to the same house
    await client.click(ADMIN_ID, f"pr:add:{h2a}")
    assert texts.PREMISE_DUPLICATE in texts_of(await client.text(ADMIN_ID, "кв. 1"))
    await client.text(ADMIN_ID, "Магазин")
    await client.text(ADMIN_ID, "80")
    await client.click(ADMIN_ID, "pr:new:0")

    units = await _all(sessionmaker, Premise)
    assert [(u.house_id, u.name, u.area, u.is_residential) for u in units] == [
        (h2a, "кв. 1", Decimal("45.60"), True),
        (h2a, "Магазин", Decimal("80.00"), False),
    ]
    flat, shop = units

    # Listing
    calls = await client.click(ACCOUNTANT, f"pr:h:{h2a}:0")
    assert "125.60" in texts_of(calls)
    assert _data(calls)[:2] == [f"pr:c:{flat.id}", f"pr:c:{shop.id}"]
    labels = [label for label, _ in buttons_of(calls)]
    assert "45.60" in labels[0] and "нежилое" in labels[1]

    # Editing: name, area, flag
    await client.click(ACCOUNTANT, f"pr:n:{flat.id}")
    assert texts.PREMISE_DUPLICATE in texts_of(await client.text(ACCOUNTANT, "Магазин"))
    await client.text(ACCOUNTANT, "кв. 1а")
    await client.click(ACCOUNTANT, f"pr:a:{flat.id}")
    assert texts.BAD_PREMISE_AREA in texts_of(await client.text(ACCOUNTANT, "0"))
    await client.text(ACCOUNTANT, "50")
    await client.click(ACCOUNTANT, f"pr:t:{shop.id}")
    units = await _all(sessionmaker, Premise)
    assert [(u.name, u.area, u.is_residential) for u in units] == [
        ("кв. 1а", Decimal("50.00"), True),
        ("Магазин", Decimal("80.00"), True),
    ]
    await client.click(ACCOUNTANT, f"pr:t:{shop.id}")

    # Explicit total area of the house: set and reset
    await client.click(ACCOUNTANT, f"pr:ht:{h2a}")
    await client.text(ACCOUNTANT, "500")
    assert next(h for h in await _all(sessionmaker, House) if h.id == h2a).total_area == Decimal("500.00")
    await client.click(ACCOUNTANT, f"pr:ht:{h2a}")
    await client.text(ACCOUNTANT, "0")
    assert next(h for h in await _all(sessionmaker, House) if h.id == h2a).total_area is None

    # Deleting asks first
    await client.click(ACCOUNTANT, f"pr:d:{shop.id}")
    assert len(await _all(sessionmaker, Premise)) == 2
    await client.click(ACCOUNTANT, f"pr:dd:{shop.id}")
    assert [u.name for u in await _all(sessionmaker, Premise)] == ["кв. 1а"]
    assert texts.PREMISE_NOT_FOUND in texts_of(await client.click(ACCOUNTANT, f"pr:c:{shop.id}"))

    # Pagination of a long list loaded from CSV by the accountant
    csv = "\n".join(f"4;кв. {n};30" for n in range(1, 46)).encode()
    assert "45" in texts_of(await client.document(ACCOUNTANT, csv))
    first = await client.click(ACCOUNTANT, f"pr:h:{houses['4']}:0")
    assert [label.split(" — ")[0] for label, _ in buttons_of(first)[:3]] == ["кв. 1", "кв. 2", "кв. 3"]
    assert f"pr:h:{houses['4']}:1" in _data(first)
    last = await client.click(ACCOUNTANT, f"pr:h:{houses['4']}:2")
    assert len([d for d in _data(last) if d.startswith("pr:c:")]) == 5
    assert "❌" in texts_of(await client.document(ACCOUNTANT, b"2a;1;60\n77;1;10\n"))

    # Excel round trip: export, edit in a spreadsheet, send back
    await client.click(ACCOUNTANT, f"pr:ht:{houses['4']}")
    await client.text(ACCOUNTANT, "2000")
    exported = next(
        c for c in await client.click(ACCOUNTANT, "pr:export") if type(c).__name__ == "SendDocument"
    )
    book = load_workbook(io.BytesIO(exported.document.data))
    sheet = book.active
    table = [row for row in sheet.iter_rows(min_row=2, values_only=True)]
    assert ("2А", "кв. 1а", 50, "да") in table and ("4", "*", 2000, None) in table
    assert len(table) == 47
    for row in sheet.iter_rows(min_row=2):
        if row[1].value == "кв. 1а":
            row[2].value, row[3].value = 55.5, "нет"
    sheet.append(["4Б", "Склад", 12, "нет"])
    edited = io.BytesIO()
    book.save(edited)
    assert "✅" in texts_of(await client.document(ACCOUNTANT, edited.getvalue()))
    units = {(u.house_id, u.name): u for u in await _all(sessionmaker, Premise)}
    assert len(units) == 47
    assert units[(h2a, "кв. 1а")].area == Decimal("55.50") and not units[(h2a, "кв. 1а")].is_residential
    assert units[(houses["4Б"], "Склад")].area == Decimal("12.00")
    assert "❌" in texts_of(await client.document(ACCOUNTANT, b"PK\x03\x04 broken"))


async def test_accounting(client, sessionmaker):
    await _add(client, STOKER, Role.STOKER)
    await _add(client, ACCOUNTANT, Role.ACCOUNTANT, "+380502222222")

    # The reports menu: no debt calculation and no separately entered price
    menu = _data(await client.click(ACCOUNTANT, "acc:reports"))
    assert menu == ["ac:month:0", "ac:month:-1", "ac:journal"]
    for gone in ("ac:debt:0", "ac:price"):
        assert texts.FORBIDDEN in texts_of(await client.click(ACCOUNTANT, gone))

    async def add_delivery(tonnes, price):
        await client.click(ACCOUNTANT, "sk:add")
        await client.text(ACCOUNTANT, tonnes)
        await client.text(ACCOUNTANT, price)

    def workbook(calls):
        document = next(c for c in calls if type(c).__name__ == "SendDocument")
        book = load_workbook(io.BytesIO(document.document.data))
        rows = [r for r in book[texts.XLSX_SUMMARY_SHEET].iter_rows(min_row=3, values_only=True)]
        return book, [r for r in rows if any(v is not None for v in r)]

    def body(calls):
        """The report text without its title line."""
        return texts_of(calls).split("\n\n", 1)[1].split("\n\n\n")[0].strip()

    # Burnt before the stock is tracked: counted, but there is nothing to price it with
    await client.text(STOKER, "2a-100")
    calls = await client.click(ACCOUNTANT, "ac:month:0")
    assert texts_of(calls).startswith("📑 <b>Отчёт за 01.")
    assert "Стоимость не рассчитана" in texts_of(calls) and "Котёл 2А: 100 кг\n" in texts_of(calls)
    assert workbook(calls)[1] == [
        ("Котёл", "Расход, кг", "Стоимость, грн"), ("2А", 100, None), ("4", 0, None), ("4Б", 0, None),
    ]

    # Two deliveries at different prices; loads are taken from the earliest one first
    await add_delivery("0.15", "9000")
    await add_delivery("0.5", "10000")
    await client.text(STOKER, "2a-100")   # 100 kg at 9 000
    await client.text(STOKER, "4-100")    # 50 kg at 9 000 + 50 kg at 10 000
    await client.text(STOKER, "2a-100")   # 100 kg at 10 000

    # On top: how many tonnes went at which price; then the cost, shared by kilograms
    # burnt (300 : 100), not by which boiler happened to hit the cheaper batch
    calls = await client.click(ACCOUNTANT, "ac:month:0")
    assert body(calls) == (
        "Израсходовано:\n"
        "0.15т - 9000грн\n"
        "0.15т - 10000грн\n"
        "0.1т - без цены\n\n"
        "Стоимость: <b>2 850 грн</b>\n\n"
        "Котёл 2А: 300 кг — 2 137.50 грн\n"
        "Котёл 4: 100 кг — 712.50 грн\n"
        "Котёл 4Б: 0 кг\n\n"
        "Итого: 400 кг"
    )
    book, rows = workbook(calls)
    assert rows == [
        ("Цена тонны, грн", "Израсходовано, т", "Сумма, грн"),
        (9000, 0.15, 1350),
        (10000, 0.15, 1500),
        ("без цены", 0.1, None),
        ("Итого", None, 2850),
        ("Котёл", "Расход, кг", "Стоимость, грн"),
        ("2А", 300, 2137.5),
        ("4", 100, 712.5),
        ("4Б", 0, 0),
    ]
    grid = book[texts.XLSX_DAILY_SHEET]
    assert [c.value for c in grid[1]] == [None, "Котел 2а", "Котел 4", "Котел 4б", "ВСЕГО"]
    filled = [
        [c.value for c in row[1:4]]
        for row in grid.iter_rows(min_row=4)
        if any(c.value is not None for c in row[1:4])
    ]
    # One row per load: a single boiler in each, adding up to the summary
    assert all(sum(v is not None for v in row) == 1 for row in filled)
    assert [sum(row[i] or 0 for row in filled) for i in range(3)] == [300, 100, 0]

    # Correcting a load shifts the queue: the first tracked load becomes 50 kg
    first_tracked = (await _all(sessionmaker, Load))[1]
    await client.click(ADMIN_ID, f"ld:e:{first_tracked.id}")
    await client.text(ADMIN_ID, "50")
    report = body(await client.click(ACCOUNTANT, "ac:month:0"))
    # 250 priced kg: 150 at 9 000 (the whole first delivery) and 100 at 10 000
    assert "0.15т - 9000грн\n0.1т - 10000грн\n0.1т - без цены" in report
    assert "Стоимость: <b>2 350 грн</b>" in report
    assert "Котёл 2А: 250 кг — 1 678.57 грн\nКотёл 4: 100 кг — 671.43 грн" in report

    # Burning beyond the stock has no price until the next delivery arrives
    for _ in range(4):
        await client.text(STOKER, "4б-100")   # 400 kg at 10 000, the stock is now empty
    await client.text(STOKER, "4б-100")       # nothing left for this one
    report = body(await client.click(ACCOUNTANT, "ac:month:0"))
    assert "0.15т - 9000грн\n0.5т - 10000грн\n0.2т - без цены" in report
    assert "Стоимость: <b>6 350 грн</b>" in report
    await add_delivery("1", "11000")
    report = body(await client.click(ACCOUNTANT, "ac:month:0"))
    # ... then the overrun is priced by the new delivery
    assert "0.15т - 9000грн\n0.5т - 10000грн\n0.1т - 11000грн\n0.1т - без цены" in report
    assert "Стоимость: <b>7 450 грн</b>" in report
    shares = [Decimal(part.split("— ")[1].replace(" грн", "").replace(" ", "")) for part in report.split("\n") if "—" in part]
    assert sum(shares) == Decimal("7450") and len(shares) == 3  # nothing is lost in rounding
    # ... and the stock view agrees: 1 t minus those 100 kg
    assert "Запасы брикетов:\n0.9т - 11000грн" in texts_of(await client.click(STOKER, "acc:stock"))

    # Previous month is empty: text only
    calls = await client.click(ACCOUNTANT, "ac:month:-1")
    assert not any(type(c).__name__ == "SendDocument" for c in calls)


async def test_user_management(client, sessionmaker):
    # Contact without a Telegram id: registered by phone, bound on first visit
    await client.contact(ADMIN_ID, "+380 50 444-44-44", None, name="Petro")
    await client.click(ADMIN_ID, "us:new:stoker")
    users = await _all(sessionmaker, User)
    pending = next(u for u in users if u.phone == "380504444444")
    assert pending.tg_id is None and pending.role == "stoker"

    newcomer = 3001
    assert menu_of(await client.text(newcomer, "/start")) == [texts.BTN_SHARE_PHONE]
    # Somebody else's contact is rejected, a wrong number is not found
    assert texts.FOREIGN_CONTACT in texts_of(await client.contact(newcomer, "380504444444", 555))
    assert str(newcomer) in texts_of(await client.contact(newcomer, "380509999999", newcomer))
    calls = await client.contact(newcomer, "380504444444", newcomer)
    assert texts.BTN_LOAD in menu_of(calls)
    assert "✅" in texts_of(await client.text(newcomer, "4-20"))

    # Role change and deactivation through the user card
    assert f"us:card:{pending.id}" not in _data(await client.click(ADMIN_ID, "us:list"))
    listing = buttons_of(await client.click(ADMIN_ID, "us:g:stoker:0"))
    assert f"us:card:{pending.id}" in [data for _, data in listing]
    await client.click(ADMIN_ID, f"us:role:{pending.id}:user")
    assert texts.UNKNOWN in texts_of(await client.text(newcomer, "4-20"))
    await client.click(ADMIN_ID, f"us:off:{pending.id}")
    assert menu_of(await client.text(newcomer, "/start")) == [texts.BTN_SHARE_PHONE]
    # Re-adding by contact re-activates the same row
    await client.contact(ADMIN_ID, "380504444444", newcomer)
    await client.click(ADMIN_ID, "us:new:accountant")
    assert texts.BTN_MANAGE in menu_of(await client.text(newcomer, "/start"))
    assert len(await _all(sessionmaker, User)) == 2

    # Admins from the environment cannot be demoted or disabled
    admin = next(u for u in await _all(sessionmaker, User) if u.tg_id == ADMIN_ID)
    assert texts.ENV_ADMIN_LOCKED in texts_of(await client.click(ADMIN_ID, f"us:role:{admin.id}:user"))
    assert texts.ENV_ADMIN_LOCKED in texts_of(await client.click(ADMIN_ID, f"us:off:{admin.id}"))
    assert texts.ENV_ADMIN_LOCKED in texts_of(await client.contact(ADMIN_ID, "380500000001", ADMIN_ID))
    # A cancelled or stale role choice creates nobody
    await client.contact(ADMIN_ID, "380505555555", 4001)
    await client.click(ADMIN_ID, "us:new:cancel")
    assert texts.CONTACT_EXPIRED in texts_of(await client.click(ADMIN_ID, "us:new:stoker"))
    assert len(await _all(sessionmaker, User)) == 2


@pytest.mark.empty_db
async def test_fresh_deployment_is_set_up_from_the_ui(client, sessionmaker):
    """With an empty database the admin builds the whole registry in the bot."""
    await _add(client, STOKER, Role.STOKER)
    await _add(client, ACCOUNTANT, Role.ACCOUNTANT, "+380502222222")

    # Nothing exists yet and nothing breaks
    assert texts.NO_BOILERS in texts_of(await client.text(STOKER, texts.BTN_LOAD))
    assert texts.NO_BOILERS in texts_of(await client.text(STOKER, "2а-40"))
    assert texts.JOURNAL_DAY_EMPTY in texts_of(await client.text(STOKER, texts.BTN_JOURNAL))
    assert "Итого" not in texts_of(await client.click(STOKER, "st:s:today:all"))
    assert "пока не заведены" in texts_of(await client.text(STOKER, "/help"))
    assert "ещё не заведены" in texts_of(await client.click(ACCOUNTANT, "pr:houses"))
    assert "❌" in texts_of(await client.document(ACCOUNTANT, "2а;кв. 1;40".encode()))
    assert await _all(sessionmaker, Load) == [] and await _all(sessionmaker, Premise) == []

    # The single admin entry point
    assert texts.BTN_MANAGE in menu_of(await client.text(ADMIN_ID, "/start"))
    assert _data(await client.text(ADMIN_ID, texts.BTN_MANAGE)) == [
        "mg:boilers", "mg:houses", "pr:houses", "nm:list", "us:list", "mg:alerts", "mg:open"
    ]

    # Boilers
    assert _data(await client.click(ADMIN_ID, "mg:boilers")) == ["bl:add", "mg:menu"]
    await client.click(ADMIN_ID, "bl:add")
    assert texts.BAD_REGISTRY_NAME in texts_of(await client.text(ADMIN_ID, "котёл № 1"))
    assert "Котёл 2А" in texts_of(await client.text(ADMIN_ID, "2a"))
    await client.click(ADMIN_ID, "bl:add")
    assert texts.BOILER_DUPLICATE in texts_of(await client.text(ADMIN_ID, "2А"))
    await client.text(ADMIN_ID, "4")
    await client.click(ADMIN_ID, "bl:add")
    await client.text(ADMIN_ID, "4b")
    boilers = {b.code: b.id for b in await _all(sessionmaker, Boiler)}
    assert list(boilers) == ["2А", "4", "4Б"]

    # Houses
    for name in ("2а", "2б", "4", "4б"):
        await client.click(ADMIN_ID, "hs:add")
        await client.text(ADMIN_ID, name)
    await client.click(ADMIN_ID, "hs:add")
    assert texts.HOUSE_DUPLICATE in texts_of(await client.text(ADMIN_ID, "2B"))
    await client.text(ADMIN_ID, "/cancel")
    houses = {h.code: h.id for h in await _all(sessionmaker, House)}
    assert list(houses) == ["2А", "2Б", "4", "4Б"]
    assert all(h.boiler_id is None for h in await _all(sessionmaker, House))

    # Linking: from the boiler side (toggle) and from the house side (choice)
    b2a = boilers["2А"]
    calls = await client.click(ADMIN_ID, f"bl:h:{b2a}")
    assert len(_data(calls)) == 5
    await client.click(ADMIN_ID, f"bl:t:{b2a}:{houses['2А']}")
    calls = await client.click(ADMIN_ID, f"bl:t:{b2a}:{houses['2Б']}")
    assert [label for label, _ in buttons_of(calls)][:2] == ["✅ Дом 2А", "✅ Дом 2Б"]
    assert "2А, 2Б" in texts_of(await client.click(ADMIN_ID, f"bl:c:{b2a}"))
    calls = await client.click(ADMIN_ID, f"hs:b:{houses['4']}")
    assert _data(calls)[:4] == [f"hs:sb:{houses['4']}:{i}" for i in (*boilers.values(), 0)]
    assert "Котёл: 4\n" in texts_of(await client.click(ADMIN_ID, f"hs:sb:{houses['4']}:{boilers['4']}"))
    await client.click(ADMIN_ID, f"hs:sb:{houses['4Б']}:{boilers['4Б']}")
    links = {h.code: h.boiler.code if h.boiler else None for h in await _all(sessionmaker, House)}
    assert links == {"2А": "2А", "2Б": "2А", "4": "4", "4Б": "4Б"}
    # Re-linking a house moves it; unlinking leaves it without a boiler
    await client.click(ADMIN_ID, f"bl:t:{boilers['4']}:{houses['2Б']}")
    await client.click(ADMIN_ID, f"bl:t:{boilers['4']}:{houses['2Б']}")
    assert next(h for h in await _all(sessionmaker, House) if h.code == "2Б").boiler_id is None
    await client.click(ADMIN_ID, f"hs:sb:{houses['2Б']}:{b2a}")

    # Everything works with the registry built by hand
    assert "✅" in texts_of(await client.text(STOKER, "2а-40"))
    assert "✅" in texts_of(await client.text(STOKER, "4-30"))
    reply = texts_of(await client.text(STOKER, "2б-40"))
    assert "❌" in reply and "2А, 4, 4Б" in reply
    assert len(_data(await client.text(STOKER, texts.BTN_LOAD))) == 3
    assert "✅" in texts_of(await client.document(ACCOUNTANT, "2а;кв. 1;40\n2Б;кв. 1;30".encode()))
    rejected = texts_of(await client.document(ACCOUNTANT, "2а;кв. 2;40\n9;кв. 1;30".encode()))
    assert "Строка 2" in rejected and "«9»" in rejected and "2А, 2Б, 4, 4Б" in rejected
    assert len(await _all(sessionmaker, Premise)) == 2  # the rejected table changed nothing
    await client.click(ADMIN_ID, f"nm:add:{b2a}")
    assert "30–40" in texts_of(await client.text(ADMIN_ID, "* * 30 40"))

    # Renaming: the stoker uses the new name at once, history stays attached
    await client.click(ADMIN_ID, f"bl:n:{b2a}")
    assert texts.BOILER_DUPLICATE in texts_of(await client.text(ADMIN_ID, "4"))
    assert "Котёл 2" in texts_of(await client.text(ADMIN_ID, "2"))
    assert "❌" in texts_of(await client.text(STOKER, "2а-35"))
    assert "✅" in texts_of(await client.text(STOKER, "2-35"))
    assert "Котел 2:" in texts_of(await client.text(STOKER, texts.BTN_JOURNAL))
    await client.click(ADMIN_ID, f"hs:n:{houses['2Б']}")
    assert "Дом 2В" in texts_of(await client.text(ADMIN_ID, "2в"))

    # Deleting a boiler that has loads only archives it
    calls = await client.click(ADMIN_ID, f"bl:d:{b2a}")
    assert "(2)" in texts_of(calls) and _data(calls) == [f"bl:dd:{b2a}", f"bl:c:{b2a}"]
    calls = await client.click(ADMIN_ID, f"bl:dd:{b2a}")
    assert texts.BOILER_ARCHIVED in texts_of(calls)
    assert [d for d in _data(calls) if d.startswith("bl:c:")] == [f"bl:c:{boilers['4']}", f"bl:c:{boilers['4Б']}"]
    assert "❌" in texts_of(await client.text(STOKER, "2-35"))
    assert len(_data(await client.text(STOKER, texts.BTN_LOAD))) == 2
    assert await _all(sessionmaker, LoadNorm) == []
    assert all(h.boiler_id != b2a for h in await _all(sessionmaker, House))
    today = texts_of(await client.click(STOKER, "st:s:today:all"))
    assert "Котёл 2: " in today and "105" in today  # 40 + 35 on the archived boiler, 30 on boiler 4
    assert "Котел 2:" in texts_of(await client.text(STOKER, texts.BTN_JOURNAL))
    assert texts.BOILER_NOT_FOUND in texts_of(await client.click(ADMIN_ID, f"bl:c:{b2a}"))
    # Adding it again under the same name brings the same boiler back
    await client.click(ADMIN_ID, "bl:add")
    await client.text(ADMIN_ID, "2")
    assert [(b.id, b.is_active) for b in await _all(sessionmaker, Boiler) if b.code == "2"] == [(b2a, True)]

    # A boiler without loads is deleted for good
    await client.click(ADMIN_ID, f"bl:dd:{boilers['4Б']}")
    assert [b.code for b in await _all(sessionmaker, Boiler)] == ["2", "4"]
    assert next(h for h in await _all(sessionmaker, House) if h.code == "4Б").boiler_id is None

    # Deleting a house removes its premises
    calls = await client.click(ADMIN_ID, f"hs:d:{houses['2А']}")
    assert "(1)" in texts_of(calls)
    await client.click(ADMIN_ID, f"hs:dd:{houses['2А']}")
    assert [h.code for h in await _all(sessionmaker, House)] == ["2В", "4", "4Б"]
    assert [p.name for p in await _all(sessionmaker, Premise)] == ["кв. 1"]
    assert texts.HOUSE_NOT_FOUND in texts_of(await client.click(ADMIN_ID, f"hs:c:{houses['2А']}"))


async def test_upgrade_of_names_stored_by_early_versions(sessionmaker):
    from sqlalchemy import update

    from bot.db import upgrade_data

    async with sessionmaker() as session:
        await session.execute(update(Boiler).where(Boiler.code == "2А").values(code="2A"))
        await session.execute(update(Boiler).where(Boiler.code == "4Б").values(code="4B"))
        await session.execute(update(House).where(House.code == "2Б").values(code="2B"))
        await session.commit()
        await upgrade_data(session)
        await upgrade_data(session)  # idempotent
    assert [b.code for b in await _all(sessionmaker, Boiler)] == ["2А", "4", "4Б"]
    assert [h.code for h in await _all(sessionmaker, House)] == ["2А", "2Б", "4", "4Б"]


async def test_names_come_from_telegram_profiles(client, sessionmaker):
    async def name_of(uid):
        return next(u.full_name for u in await _all(sessionmaker, User) if u.tg_id == uid)

    # The person has not opened the bot yet: the contact name is a placeholder
    await client.contact(ADMIN_ID, "+380501111111", STOKER, name="Вася котельная")
    assert "Вася котельная" in texts_of(await client.click(ADMIN_ID, "us:new:stoker"))
    assert await name_of(STOKER) == "Вася котельная"
    # ... until their first message, then their own Telegram name is used
    client.names[STOKER] = "Василий"
    await client.text(STOKER, "2а-40")
    assert await name_of(STOKER) == "Василий"
    assert '(<a href="tg://user?id=2001">Василий</a>)' in texts_of(await client.text(STOKER, texts.BTN_JOURNAL))
    # A changed profile name is picked up on the next message
    client.names[STOKER] = "Василий Петренко"
    assert ">Василий Петренко</a>)" in texts_of(await client.text(STOKER, texts.BTN_JOURNAL))
    # With a public @username the link points to it; removing it falls back to the id
    client.usernames[STOKER] = "vasyl_p"
    assert '(<a href="https://t.me/vasyl_p">Василий Петренко</a>)' in texts_of(
        await client.text(STOKER, texts.BTN_JOURNAL)
    )
    load = (await _all(sessionmaker, Load))[0]
    assert 'Внёс: <a href="https://t.me/vasyl_p">' in texts_of(await client.click(STOKER, f"ld:c:{load.id}"))
    del client.usernames[STOKER]
    assert '(<a href="tg://user?id=2001">' in texts_of(await client.text(STOKER, texts.BTN_JOURNAL))
    # Re-sharing the contact (e.g. to change the role) does not bring the contact name back
    await client.contact(ADMIN_ID, "+380501111111", STOKER, name="Вася котельная")
    assert "Василий Петренко" in texts_of(await client.click(ADMIN_ID, "us:new:stoker"))
    assert await name_of(STOKER) == "Василий Петренко"

    # A person who already opened the bot gets the profile name at once
    client.transport.profiles[ACCOUNTANT] = "Олена"
    client.transport.profile_usernames[ACCOUNTANT] = "olena_buh"
    await client.contact(ADMIN_ID, "+380502222222", ACCOUNTANT, name="Бухгалтер ОСББ")
    assert "Олена" in texts_of(await client.click(ADMIN_ID, "us:new:accountant"))
    assert await name_of(ACCOUNTANT) == "Олена"
    accountant = next(u for u in await _all(sessionmaker, User) if u.tg_id == ACCOUNTANT)
    card = texts_of(await client.click(ADMIN_ID, f"us:card:{accountant.id}"))
    assert '<a href="https://t.me/olena_buh">Олена</a>' in card

    # Added by phone only: bound later with the profile name
    await client.contact(ADMIN_ID, "+380503333333", None, name="Сосед")
    await client.click(ADMIN_ID, "us:new:user")
    pending = next(u for u in await _all(sessionmaker, User) if u.phone == "380503333333")
    # Nobody to link to yet: plain text
    assert "<b>Сосед</b>" in texts_of(await client.click(ADMIN_ID, f"us:card:{pending.id}"))
    client.names[VIEWER] = "Ігор"
    await client.contact(VIEWER, "380503333333", VIEWER)
    assert await name_of(VIEWER) == "Ігор"

    # Admins from the environment follow their profile too; long names are cut
    client.names[ADMIN_ID] = "Я" * 200
    await client.text(ADMIN_ID, "/start")
    assert await name_of(ADMIN_ID) == "Я" * 128


async def test_adding_a_user_by_telegram_id(client, sessionmaker):
    """For people whose privacy settings forbid sharing their contact."""
    newcomer = 5001
    # The person finds out their id from the bot
    assert str(newcomer) in texts_of(await client.text(newcomer, "/id"))

    assert "us:addid" in _data(await client.click(ADMIN_ID, "us:list"))
    await client.click(ADMIN_ID, "us:addid")
    for bad in ("abc", "-5", "0", "12 34", "9" * 20):
        assert texts.BAD_USER_ID in texts_of(await client.text(ADMIN_ID, bad))
    assert await _all(sessionmaker, User) != [] and len(await _all(sessionmaker, User)) == 1

    calls = await client.text(ADMIN_ID, f" {newcomer} ")
    assert f"ID {newcomer}" in texts_of(calls) and "us:new:stoker" in _data(calls)
    assert len(await _all(sessionmaker, User)) == 1  # nothing is created before the role is chosen
    await client.click(ADMIN_ID, "us:new:stoker")
    added = next(u for u in await _all(sessionmaker, User) if u.tg_id == newcomer)
    assert (added.role, added.phone, added.full_name, added.is_active) == ("stoker", None, "", True)
    # No name yet: the id stands in for it
    assert str(newcomer) in texts_of(await client.click(ADMIN_ID, f"us:card:{added.id}"))

    # The person gets access at once and their profile name appears
    client.names[newcomer] = "Юрий"
    client.usernames[newcomer] = "yuriy"
    assert texts.BTN_LOAD in menu_of(await client.text(newcomer, "/start"))
    assert "✅" in texts_of(await client.text(newcomer, "4-20"))
    assert '(<a href="https://t.me/yuriy">Юрий</a>)' in texts_of(await client.text(newcomer, texts.BTN_JOURNAL))

    # Somebody who already opened the bot is added with the profile name straight away
    client.transport.profiles[5002] = "Олена"
    await client.click(ADMIN_ID, "us:addid")
    await client.text(ADMIN_ID, "5002")
    assert "Олена" in texts_of(await client.click(ADMIN_ID, "us:new:accountant"))

    # Typing an id that already exists opens that person's card; no duplicate
    await client.click(ADMIN_ID, "us:addid")
    calls = await client.text(ADMIN_ID, str(newcomer))
    assert ">Юрий</a>" in texts_of(calls) and f"us:role:{added.id}:user" in _data(calls)
    await client.click(ADMIN_ID, f"us:role:{added.id}:user")
    users = await _all(sessionmaker, User)
    assert [(u.tg_id, u.role, u.full_name) for u in users if u.tg_id == newcomer] == [(newcomer, "user", "Юрий")]
    assert len(users) == 3

    # Environment admins cannot be re-added this way; other roles cannot use it at all
    await client.click(ADMIN_ID, "us:addid")
    assert texts.ENV_ADMIN_LOCKED in texts_of(await client.text(ADMIN_ID, str(ADMIN_ID)))
    assert texts.FORBIDDEN in texts_of(await client.click(5002, "us:addid"))
    # A stale role button after a cancelled input creates nobody
    await client.click(ADMIN_ID, "us:addid")
    await client.text(ADMIN_ID, "/cancel")
    assert texts.CONTACT_EXPIRED in texts_of(await client.click(ADMIN_ID, "us:new:stoker"))
    assert len(await _all(sessionmaker, User)) == 3


async def test_username_stands_in_for_a_missing_name(client, sessionmaker):
    hidden = 6001
    # Added by id; the profile "name" is an invisible filler, but there is a @username
    client.transport.profiles[hidden] = "\u3164"
    client.transport.profile_usernames[hidden] = "night_stoker"
    await client.click(ADMIN_ID, "us:addid")
    await client.text(ADMIN_ID, str(hidden))
    assert "@night_stoker" in texts_of(await client.click(ADMIN_ID, "us:new:stoker"))
    user = next(u for u in await _all(sessionmaker, User) if u.tg_id == hidden)
    assert (user.full_name, user.username) == ("", "night_stoker")
    labels = [label for label, _ in buttons_of(await client.click(ADMIN_ID, "us:g:stoker:0"))]
    assert "@night_stoker" in labels

    # The same when the person writes with such a name: the nick is shown and linked
    client.names[hidden] = "\u200b \u3164"
    client.usernames[hidden] = "night_stoker"
    await client.text(hidden, "4-20")
    assert '(<a href="https://t.me/night_stoker">@night_stoker</a>)' in texts_of(
        await client.text(hidden, texts.BTN_JOURNAL)
    )
    # A readable name wins as soon as it appears, and a later blank one does not erase it
    client.names[hidden] = "Микола"
    assert ">Микола</a>)" in texts_of(await client.text(hidden, texts.BTN_JOURNAL))
    client.names[hidden] = "\u3164"
    assert ">Микола</a>)" in texts_of(await client.text(hidden, texts.BTN_JOURNAL))

    # Neither name nor nick (never opened the bot, no profile available): the id is shown
    await client.click(ADMIN_ID, "us:addid")
    await client.text(ADMIN_ID, "6002")
    assert "6002" in texts_of(await client.click(ADMIN_ID, "us:new:user"))


async def test_open_access(client, sessionmaker):
    async def user(uid):
        return next((u for u in await _all(sessionmaker, User) if u.tg_id == uid), None)

    # Closed (the harness default): a stranger gets nothing and is not stored
    assert menu_of(await client.text(STRANGER, "/start")) == [texts.BTN_SHARE_PHONE]
    assert await user(STRANGER) is None

    # Only the admin sees and flips the switch
    assert texts.FORBIDDEN in texts_of(await client.click(STRANGER, "mg:open"))
    assert (texts.IB_OPEN_OFF, "mg:open") in buttons_of(await client.text(ADMIN_ID, texts.BTN_MANAGE))
    calls = await client.click(ADMIN_ID, "mg:open")
    assert texts.OPEN_ACCESS_ON in texts_of(calls) and (texts.IB_OPEN_ON, "mg:open") in buttons_of(calls)

    # Now anybody who opens the bot becomes a read-only user with their Telegram name
    client.names[STRANGER] = "Сосед"
    client.usernames[STRANGER] = "neighbour"
    calls = await client.text(STRANGER, "/start")
    assert set(menu_of(calls)) == {
        texts.BTN_JOURNAL, texts.BTN_ACCOUNT, texts.BTN_NORMS, texts.BTN_HELP
    }
    stranger = await user(STRANGER)
    assert (stranger.role, stranger.full_name, stranger.username) == ("user", "Сосед", "neighbour")

    # They see the journal with stokers' names, but cannot do anything else
    await _add(client, STOKER, Role.STOKER)
    await client.text(STOKER, "2а-40")
    assert '(<a href="tg://user?id=2001">User2001</a>)' in texts_of(await client.text(STRANGER, texts.BTN_JOURNAL))
    assert "Котёл 2А: " in texts_of(await client.click(STRANGER, "st:s:today:all"))
    assert texts.UNKNOWN in texts_of(await client.text(STRANGER, "2а-40"))
    for button in (texts.BTN_LOAD, texts.BTN_MANAGE):
        assert texts.UNKNOWN in texts_of(await client.text(STRANGER, button))
    for data in ("ld:b:1", "ac:month:0", "pr:h:1:0", "mg:menu", "us:list", "nm:add:1", "bl:add"):
        assert texts.FORBIDDEN in texts_of(await client.click(STRANGER, data))
    assert len(await _all(sessionmaker, Load)) == 1

    # The first update may be anything, e.g. a menu text typed by hand
    assert texts.JOURNAL_DAY_EMPTY not in texts_of(await client.text(7001, texts.BTN_JOURNAL))
    assert (await user(7001)).role == "user"

    # The admin promotes or disables them as usual; a disabled one does not come back
    await client.click(ADMIN_ID, f"us:role:{stranger.id}:stoker")
    assert "✅" in texts_of(await client.text(STRANGER, "4-20"))
    await client.click(ADMIN_ID, f"us:off:{stranger.id}")
    assert menu_of(await client.text(STRANGER, "/start")) == [texts.BTN_SHARE_PHONE]
    assert (await user(STRANGER)).is_active is False

    # A role pre-assigned to a phone number: the person arrives as a plain user,
    # then shares their own number and receives that role (no duplicate account)
    await client.contact(ADMIN_ID, "+380 50 777-77-77", None, name="Кочегар по номеру")
    await client.click(ADMIN_ID, "us:new:stoker")
    before = len(await _all(sessionmaker, User))
    assert texts.BTN_LOAD not in menu_of(await client.text(7002, "/start"))
    assert texts.UNKNOWN in texts_of(await client.contact(7002, "380507777777", 555))    # not their own
    assert texts.UNKNOWN in texts_of(await client.contact(7002, "380500000000", 7002))   # unknown number
    calls = await client.contact(7002, "380507777777", 7002)
    assert texts.BTN_LOAD in menu_of(calls)
    claimed = await user(7002)
    assert (claimed.role, claimed.phone, claimed.full_name) == ("stoker", "380507777777", "User7002")
    assert len(await _all(sessionmaker, User)) == before  # +1 newcomer, -1 merged placeholder

    # Switching it off stops new registrations; those already in stay
    assert texts.OPEN_ACCESS_OFF in texts_of(await client.click(ADMIN_ID, "mg:open"))
    assert menu_of(await client.text(7003, "/start")) == [texts.BTN_SHARE_PHONE]
    assert await user(7003) is None
    assert texts.BTN_JOURNAL in menu_of(await client.text(7001, "/start"))


def test_open_access_default_comes_from_the_environment():
    base = {"BOT_TOKEN": "t"}
    assert load_settings(base).open_access is True
    assert load_settings({**base, "OPEN_ACCESS": "false"}).open_access is False
    assert load_settings({**base, "OPEN_ACCESS": "On"}).open_access is True


async def test_user_list_shows_staff_only_and_is_paged(client, sessionmaker):
    from sqlalchemy import update

    await _add(client, STOKER, Role.STOKER, "+380501111111")
    await _add(client, ACCOUNTANT, Role.ACCOUNTANT, "+380502222222")
    # 45 residents came in through open access
    await client.click(ADMIN_ID, "mg:open")
    for uid in range(8001, 8046):
        client.names[uid] = f"Житель {uid - 8000:02d}"
        await client.text(uid, "/start")

    # Groups of staff only: plain users are a number, not buttons
    calls = await client.click(ADMIN_ID, "us:list")
    assert "Обычных пользователей: 45" in texts_of(calls)
    assert buttons_of(calls) == [
        ("Администраторы (1)", "us:g:admin:0"),
        ("Бухгалтеры (1)", "us:g:accountant:0"),
        ("Кочегары (1)", "us:g:stoker:0"),
        (texts.IB_ADD_BY_ID, "us:addid"),
        (texts.IB_ADD_USER, "us:add"),
        (texts.IB_MANAGE, "mg:menu"),
    ]
    assert texts.USER_NOT_FOUND in texts_of(await client.click(ADMIN_ID, "us:g:user:0"))
    assert texts.USER_NOT_FOUND in texts_of(await client.click(ADMIN_ID, "us:g:boss:0"))

    calls = await client.click(ADMIN_ID, "us:g:stoker:0")
    assert "Кочегары: 1" in texts_of(calls) and "Страница" not in texts_of(calls)
    # The stoker has not written to the bot yet, so the contact name still stands in
    assert [label for label, _ in buttons_of(calls)] == ["U2001", texts.IB_BACK]

    # A plain user is reached by id: the card allows promoting or disabling
    resident = next(u for u in await _all(sessionmaker, User) if u.tg_id == 8001)
    await client.click(ADMIN_ID, "us:addid")
    calls = await client.text(ADMIN_ID, "8001")
    assert ">Житель 01</a>" in texts_of(calls)
    assert _data(calls)[-1] == "us:list"  # plain users have no list to go back to
    assert _data(await client.click(ADMIN_ID, f"us:role:{resident.id}:stoker"))[-1] == "us:g:stoker:0"
    assert ("Кочегары (2)", "us:g:stoker:0") in buttons_of(await client.click(ADMIN_ID, "us:list"))
    # A disabled account moves to its own group, which appears only when not empty
    other = next(u for u in await _all(sessionmaker, User) if u.tg_id == 8002)
    assert _data(await client.click(ADMIN_ID, f"us:off:{other.id}"))[-1] == "us:g:off:0"
    calls = await client.click(ADMIN_ID, "us:list")
    assert ("Отключённые (1)", "us:g:off:0") in buttons_of(calls) and "пользователей: 43" in texts_of(calls)
    assert [label for label, _ in buttons_of(await client.click(ADMIN_ID, "us:g:off:0"))][0] == "Житель 02"

    # A long staff group is paged by 20 and ordered by name
    async with sessionmaker() as session:
        await session.execute(
            update(User).where(User.tg_id.between(8003, 8045)).values(role=Role.STOKER.value)
        )
        await session.commit()
    first = await client.click(ADMIN_ID, "us:g:stoker:0")
    assert "Кочегары: 45" in texts_of(first) and "Страница 1 из 3" in texts_of(first)
    labels = [label for label, _ in buttons_of(first)]
    assert labels[:20] == ["U2001", "Житель 01"] + [f"Житель {n:02d}" for n in range(3, 21)]
    assert _data(first)[20:] == ["us:g:stoker:1", "us:list"]
    assert _data(await client.click(ADMIN_ID, "us:g:stoker:1"))[20:] == [
        "us:g:stoker:0", "us:g:stoker:2", "us:list"
    ]
    last = await client.click(ADMIN_ID, "us:g:stoker:2")
    assert [label for label, _ in buttons_of(last)][:5] == [f"Житель {n:02d}" for n in range(41, 46)]
    assert _data(last)[5:] == ["us:g:stoker:1", "us:list"]
    assert "Страница 3 из 3" in texts_of(await client.click(ADMIN_ID, "us:g:stoker:99"))

    # Only the admin can browse users
    for data in ("us:list", "us:g:stoker:0", f"us:card:{resident.id}", "us:addid"):
        assert texts.FORBIDDEN in texts_of(await client.click(ACCOUNTANT, data))


async def test_stock(client, sessionmaker):
    await _add(client, STOKER, Role.STOKER, "+380501111111")
    await _add(client, ACCOUNTANT, Role.ACCOUNTANT, "+380502222222")
    await _add(client, VIEWER, Role.USER, "+380503333333")

    for uid in (STOKER, ACCOUNTANT, VIEWER, ADMIN_ID):
        await client.text(uid, "/start")

    # What was burnt before the stock started to be tracked is not subtracted later
    await client.text(STOKER, "2а-100")

    # Everybody can look; only the accountant and the admin get the buttons
    for uid in (VIEWER, STOKER):
        calls = await client.click(uid, "acc:stock")
        assert texts_of(calls) == texts.STOCK_EMPTY and buttons_of(calls) == []
    for uid in (ACCOUNTANT, ADMIN_ID):
        assert _data(await client.click(uid, "acc:stock")) == ["sk:add", "sk:log"]
    assert texts.STOCK_JOURNAL_EMPTY in texts_of(await client.click(ACCOUNTANT, "sk:log"))
    for uid in (VIEWER, STOKER, STRANGER):
        for data in ("sk:add", "sk:log", "sk:d:1", "sk:dd:1"):
            assert texts.FORBIDDEN in texts_of(await client.click(uid, data))

    # The accountant enters a delivery: tonnes, then the price per tonne
    await client.click(ACCOUNTANT, "sk:add")
    for bad in ("много", "0", "-2", "99999"):
        assert texts.BAD_STOCK_TONNES in texts_of(await client.text(ACCOUNTANT, bad))
    await client.text(ACCOUNTANT, "1,5")
    for bad in ("дорого", "0", "-1"):
        assert texts.BAD_STOCK_PRICE in texts_of(await client.text(ACCOUNTANT, bad))
    assert await _all(sessionmaker, StockDelivery) == []
    reply = texts_of(await client.text(ACCOUNTANT, "9 500"))
    assert reply == (
        "✅ Внесено: 1.5 т по 9 500 грн\n\n"
        "Запасы брикетов:\n1.5т - 9500грн\n\nСредняя цена: 9 500 грн / тонна"
    )
    # The admin adds a second, more expensive batch
    await client.click(ADMIN_ID, "sk:add")
    await client.text(ADMIN_ID, "2")
    await client.text(ADMIN_ID, "10200,50")
    rows = await _all(sessionmaker, StockDelivery)
    assert [(r.tonnes, r.price_per_ton, r.user.tg_id) for r in rows] == [
        (Decimal("1.500"), Decimal("9500.00"), ACCOUNTANT),
        (Decimal("2.000"), Decimal("10200.50"), ADMIN_ID),
    ]

    # A plain user sees the stock grouped by price and the average price of a tonne
    assert texts_of(await client.click(VIEWER, "acc:stock")) == (
        "Запасы брикетов:\n"
        "1.5т - 9500грн\n2т - 10200.50грн\n\n"
        "Средняя цена: 9 900.29 грн / тонна"
    )

    # Loads consume the oldest batch first
    for _ in range(3):
        await client.text(STOKER, "2а-100")
    await client.text(STOKER, "4-50")
    assert texts_of(await client.click(STOKER, "acc:stock")) == (
        "Запасы брикетов:\n"
        "1.15т - 9500грн\n2т - 10200.50грн\n\n"
        "Средняя цена: 9 944.76 грн / тонна"
    )
    # A corrected or deleted load changes the stock accordingly
    last = (await _all(sessionmaker, Load))[-1]
    await client.click(STOKER, f"ld:dd:{last.id}")
    assert "1.2т - 9500грн\n2т - 10200.50грн" in texts_of(await client.click(VIEWER, "acc:stock"))

    # The journal: who entered what; a wrong entry is cancelled, not erased
    calls = await client.click(ACCOUNTANT, "sk:log")
    journal = re.sub(r"\d\d\.\d\d\.\d{4} \d\d:\d\d", "DATE", texts_of(calls)).strip()
    assert journal == (
        "Журнал пополнений:\n"
        'DATE - 2 т по 10 200.50 грн (<a href="tg://user?id=1000">User1000</a>)\n'
        'DATE - 1.5 т по 9 500 грн (<a href="tg://user?id=2002">User2002</a>)'
    )
    assert _data(calls) == [f"sk:d:{rows[1].id}", f"sk:d:{rows[0].id}"]
    calls = await client.click(ACCOUNTANT, f"sk:d:{rows[0].id}")
    assert "Отменить пополнение" in texts_of(calls) and _data(calls) == [f"sk:dd:{rows[0].id}", "sk:back"]
    assert "1.2т - 9500грн" in texts_of(await client.click(VIEWER, "acc:stock"))  # only asked so far
    assert _data(await client.click(ACCOUNTANT, "sk:back")) == [f"sk:d:{rows[1].id}", f"sk:d:{rows[0].id}"]
    calls = await client.click(ACCOUNTANT, f"sk:dd:{rows[0].id}")
    assert "<s>" in texts_of(calls) and "отменено" in texts_of(calls)
    assert _data(calls) == [f"sk:d:{rows[1].id}"]
    assert texts.STOCK_ENTRY_NOT_FOUND in texts_of(await client.click(ACCOUNTANT, f"sk:dd:{rows[0].id}"))
    cancelled = (await _all(sessionmaker, StockDelivery))[0]
    assert cancelled.is_deleted and cancelled.remover.tg_id == ACCOUNTANT and cancelled.deleted_at
    # Now the 2 t batch is the only one and the 300 kg burnt come out of it
    assert texts_of(await client.click(VIEWER, "acc:stock")) == (
        "Запасы брикетов:\n1.7т - 10200.50грн\n\nСредняя цена: 10 200.50 грн / тонна"
    )

    # Burning more than was ever entered shows a negative balance
    await client.click(ADMIN_ID, f"sk:dd:{rows[1].id}")
    await client.click(ADMIN_ID, "sk:add")
    await client.text(ADMIN_ID, "0.05")
    await client.text(ADMIN_ID, "9000")
    await client.text(STOKER, "4б-100")
    assert texts_of(await client.click(VIEWER, "acc:stock")) == (
        "Запасы брикетов: −0.05т"
    )
    # A new delivery first covers the negative balance
    await client.click(ADMIN_ID, "sk:add")
    await client.text(ADMIN_ID, "1")
    await client.text(ADMIN_ID, "9000")
    assert "Запасы брикетов:\n0.95т - 9000грн" in texts_of(await client.click(VIEWER, "acc:stock"))

    # A menu button pressed mid-entry is not taken for a number
    await client.click(ACCOUNTANT, "sk:add")
    assert "Запасы брикетов" in texts_of(await client.click(ACCOUNTANT, "acc:stock"))
    assert len(await _all(sessionmaker, StockDelivery)) == 4


async def test_menu_refreshes_itself(client, sessionmaker):
    """People get new buttons and the menu of a new role without typing /start."""
    def notices(calls):
        return [c for c in calls if getattr(c, "text", None) == texts.MENU_UPDATED]

    async def stored(uid):
        return next(u.menu_hash for u in await _all(sessionmaker, User) if u.tg_id == uid)

    await _add(client, STOKER, Role.STOKER)

    # Never had a menu: the first message brings it, then the message is handled as usual
    calls = await client.text(STOKER, "2а-40")
    assert len(notices(calls)) == 1 and texts.BTN_LOAD in menu_of(calls)
    assert "✅" in texts_of(calls) and len(await _all(sessionmaker, Load)) == 1
    # Up to date now: nothing extra on later messages
    assert notices(await client.text(STOKER, "2а-40")) == []
    assert notices(await client.text(STOKER, texts.BTN_JOURNAL)) == []

    # /start already answers with the menu: no separate notice, but it counts as delivered
    assert notices(await client.text(ADMIN_ID, "/start")) == []
    assert notices(await client.text(ADMIN_ID, texts.BTN_ACCOUNT)) == []

    # A role change gives the person their new menu on the next message
    stoker = next(u for u in await _all(sessionmaker, User) if u.tg_id == STOKER)
    await client.click(ADMIN_ID, f"us:role:{stoker.id}:accountant")
    calls = await client.text(STOKER, texts.BTN_JOURNAL)
    assert len(notices(calls)) == 1
    assert texts.BTN_MANAGE in menu_of(calls) and texts.BTN_LOAD not in menu_of(calls)
    assert notices(await client.text(STOKER, texts.BTN_JOURNAL)) == []

    # A release that changes the menu: the stored fingerprint no longer matches
    assert await stored(ADMIN_ID) == kb.menu_hash("admin") != kb.menu_hash("user")
    async with sessionmaker() as session:
        from sqlalchemy import update
        await session.execute(update(User).values(menu_hash="outdated"))
        await session.commit()
    calls = await client.text(ADMIN_ID, texts.BTN_ACCOUNT)
    assert len(notices(calls)) == 1 and set(menu_of(calls)) == set(texts.MENU_BUTTONS - texts.RETIRED_BUTTONS)
    # The admin has every section of the accounting menu, and the stock buttons
    assert _data(calls) == ["acc:stats", "acc:stock", "acc:reports"]
    assert _data(await client.click(ADMIN_ID, "acc:stock")) == ["sk:add", "sk:log"]
    assert notices(await client.text(ADMIN_ID, texts.BTN_ACCOUNT)) == []

    # Inline buttons do not trigger it; strangers get nothing
    assert notices(await client.click(STOKER, "st:s:today:all")) == []
    assert notices(await client.text(STRANGER, "hello")) == []


# --- stoking schedule ----------------------------------------------------------
STOKER2 = 2010


async def _schedule_setup(client):
    """Two stokers; boilers 4 and 4Б are tended together, as at the customer's."""
    client.names.update({STOKER: "Юрий", STOKER2: "Пётр", ADMIN_ID: "Константин"})
    await _add(client, STOKER, Role.STOKER, "+380501111111")
    await _add(client, STOKER2, Role.STOKER, "+380502222222")
    await client.text(STOKER, "/start")
    await client.text(STOKER2, "/start")
    assert "bl:w:3" in _data(await client.click(ADMIN_ID, "bl:c:3"))
    assert _data(await client.click(ADMIN_ID, "bl:w:3")) == ["bl:sw:3:0", "bl:sw:3:1", "bl:sw:3:2", "bl:c:3"]
    await client.click(ADMIN_ID, "bl:sw:3:2")
    slots = schedule.next_slots(datetime.now(timezone.utc), KYIV)
    return slots, [schedule.slot_key(s) for s in slots]


def _sent_to(calls, uid):
    return "\n".join(c.text for c in calls if type(c).__name__ == "SendMessage" and c.chat_id == uid)


async def test_schedule_booking(client, sessionmaker):
    slots, keys = await _schedule_setup(client)
    calls = await client.text(STOKER, texts.BTN_SCHEDULE)
    assert texts_of(calls) == "График топки"
    grid = buttons_of(calls)
    assert [label for label, _ in grid[:2]] == ["Котел 2а", "Котел 4,4б"] and len(grid) == 2 + 8 * 2
    assert grid[2] == (f"🟢 {texts.fmt_slot(slots[0])}", f"gr:s:1:{keys[0]}")
    assert all(label.startswith("🟢") for label, _ in grid[2:])
    assert all(len(data.encode()) <= 64 for _, data in grid)

    # One tap books a free slot
    a, b = f"1:{keys[1]}", f"2:{keys[1]}"
    calls = await client.click(STOKER, f"gr:s:{a}")
    assert (f"🟡 {texts.fmt_slot(slots[1])} Юрий", f"gr:s:{a}") in buttons_of(calls)
    assert (f"🟢 {texts.fmt_slot(slots[1])}", f"gr:s:{b}") in buttons_of(calls)
    assert "Записано: Котел 2а" in texts_of(calls)
    # The own slot offers the second column too
    stoker = next(u for u in await _all(sessionmaker, User) if u.tg_id == STOKER)
    second = next(u for u in await _all(sessionmaker, User) if u.tg_id == STOKER2)
    assert _data(await client.click(STOKER, f"gr:s:{a}")) == [f"gr:free:{a}", f"gr:s:{b}", f"gr:day:{a}:0", "gr:grid"]
    await client.click(STOKER, f"gr:s:{b}")
    assert len(await _all(sessionmaker, ShiftBooking)) == 2

    # Somebody else's slot: only after a confirmation, and the person is told
    calls = await client.click(STOKER2, f"gr:s:{a}")
    assert "Забрать себе?" in texts_of(calls) and _data(calls) == [f"gr:take:{a}:{stoker.id}", "gr:grid"]
    assert [b.user_id for b in await _all(sessionmaker, ShiftBooking)] == [stoker.id] * 2
    calls = await client.click(STOKER2, f"gr:take:{a}:{stoker.id}")
    assert "вместо вас топит" in _sent_to(calls, STOKER) and "Пётр" in _sent_to(calls, STOKER)
    # An outdated confirmation changes nothing, nor does releasing what is not yours
    calls = await client.click(ADMIN_ID, f"gr:take:{a}:{stoker.id}")
    assert texts.SLOT_CHANGED in texts_of(calls) and _sent_to(calls, STOKER2) == ""
    assert texts.SLOT_CHANGED in texts_of(await client.click(STOKER, f"gr:free:{a}"))
    assert {b.boiler_id: b.user_id for b in await _all(sessionmaker, ShiftBooking)} == {1: second.id, 2: stoker.id}

    await client.click(STOKER2, f"gr:free:{a}")
    assert [b.boiler_id for b in await _all(sessionmaker, ShiftBooking)] == [2]
    # Time that has passed, a boiler that has no column of its own
    assert texts.SLOT_PAST in texts_of(await client.click(STOKER, "gr:s:1:2020010106"))
    assert texts.SLOT_PAST in texts_of(await client.click(STOKER, f"gr:s:3:{keys[1]}"))

    # A person who is no longer a stoker holds nothing; a deleted boiler takes its bookings along
    await client.click(ADMIN_ID, f"us:role:{stoker.id}:user")
    assert texts_of(await client.text(ADMIN_ID, texts.BTN_SCHEDULE)) == "График топки"
    await client.click(ADMIN_ID, "bl:dd:2")
    assert await _all(sessionmaker, ShiftBooking) == []
    assert [label for label, _ in buttons_of(await client.text(ADMIN_ID, texts.BTN_SCHEDULE))[:2]] == ["Котел 2а", "Котел 4б"]


async def test_schedule_every_day(client, sessionmaker):
    slots, keys = await _schedule_setup(client)
    first, later = f"1:{keys[0]}", f"1:{keys[4]}"  # the same hour on two days
    users = {u.tg_id: u.id for u in await _all(sessionmaker, User)}
    taken = lambda calls: [d for label, d in buttons_of(calls) if label.startswith("🟡")]

    await client.click(STOKER, f"gr:s:{first}")
    calls = await client.click(STOKER, f"gr:day:{first}:0")
    assert taken(calls) == [f"gr:s:{first}", f"gr:s:{later}"]
    assert await _all(sessionmaker, ShiftBooking) == []

    # Giving up or losing one day leaves the other days alone
    assert taken(await client.click(STOKER, f"gr:free:{first}")) == [f"gr:s:{later}"]
    calls = await client.click(STOKER2, f"gr:take:{later}:{users[STOKER]}")
    assert "дальше по графику вы" in _sent_to(calls, STOKER)
    # Released by the substitute it is free, not silently back with the first person
    assert taken(await client.click(STOKER2, f"gr:free:{later}")) == []
    # The daily holder takes the day back: it is the daily booking again
    calls = await client.click(STOKER, f"gr:s:{later}")
    assert taken(calls) == [f"gr:s:{later}"]
    assert "каждый день" in texts_of(await client.click(STOKER, f"gr:s:{later}"))

    # The whole hour changes hands only after a separate confirmation
    await client.click(STOKER2, f"gr:s:{first}")
    calls = await client.click(STOKER2, f"gr:day:{first}:0")
    assert "насовсем" in texts_of(calls) and f"gr:day:{first}:{users[STOKER]}" in _data(calls)
    calls = await client.click(STOKER2, f"gr:day:{first}:{users[STOKER]}")
    assert "теперь топит" in _sent_to(calls, STOKER) and taken(calls) == [f"gr:s:{first}", f"gr:s:{later}"]

    # Cancelling: the holder or an admin, who is the only one offered it
    drop = f"gr:nod:{first}:{users[STOKER2]}"
    assert texts.FORBIDDEN in texts_of(await client.click(STOKER, drop))
    assert drop not in _data(await client.click(STOKER, f"gr:s:{first}"))
    assert drop in _data(await client.click(ADMIN_ID, f"gr:s:{first}"))
    calls = await client.click(ADMIN_ID, drop)
    assert taken(calls) == [] and "снимает" in _sent_to(calls, STOKER2)


async def test_schedule_free_slot_warning(client, sessionmaker):
    await _schedule_setup(client)
    upcoming = schedule.next_slots(datetime.now(timezone.utc), KYIV)
    slot = next(s for s in upcoming if s.hour != 6)
    keys = [schedule.slot_key(slot)]

    async def check(minutes):
        client.transport.calls.clear()
        await warn_free_slots(client.bot, sessionmaker, KYIV, slot - timedelta(minutes=minutes))
        return list(client.transport.calls)

    await client.click(STOKER, f"gr:s:1:{keys[0]}")
    assert await check(16) == []
    # Only the free column, to every stoker and admin, once
    calls = await check(15)
    assert {c.chat_id for c in calls} == {ADMIN_ID, STOKER, STOKER2}
    assert calls[0].text == f"⚠️ Топка в {slot:%H:%M} (через 15 мин) никем не занята:\nКотел 4,4б"
    assert _data(calls[:1]) == [f"gr:s:2:{keys[0]}"]
    assert await check(14) == []
    # Given up at the last moment: the warning comes for that column as well
    await client.click(STOKER, f"gr:free:1:{keys[0]}")
    calls = await check(10)
    assert len(calls) == 3 and calls[0].text.endswith("(через 10 мин) никем не занята:\nКотел 2а")
    assert await check(9) == []
    # Nobody is woken up because of the 06:00 slot unless the admin asks for it
    slot = next(s for s in upcoming if s.hour == 6)
    assert await check(15) == [] and await check(1) == []
    # The button of the warning books the slot
    assert "Записано: Котел 4,4б" in texts_of(await client.click(STOKER2, f"gr:s:2:{keys[0]}"))


async def test_schedule_alert_switches(client, sessionmaker):
    await _schedule_setup(client)
    calls = await client.click(ADMIN_ID, "mg:alerts")
    assert buttons_of(calls) == [
        ("Котел 2а", "gr:title"), ("Котел 4,4б", "gr:title"),
        ("🔔 00:00", "mg:al:1:0"), ("🔔 00:00", "mg:al:2:0"),
        ("🔕 06:00", "mg:al:1:6"), ("🔕 06:00", "mg:al:2:6"),
        ("🔔 12:00", "mg:al:1:12"), ("🔔 12:00", "mg:al:2:12"),
        ("🔔 18:00", "mg:al:1:18"), ("🔔 18:00", "mg:al:2:18"),
        (texts.IB_MANAGE, "mg:menu"),
    ]
    assert texts.FORBIDDEN in texts_of(await client.click(STOKER, "mg:alerts"))
    assert texts.FORBIDDEN in texts_of(await client.click(STOKER, "mg:al:1:12"))

    upcoming = schedule.next_slots(datetime.now(timezone.utc), KYIV)

    async def warned(hour):
        slot = next(s for s in upcoming if s.hour == hour)
        client.transport.calls.clear()
        await warn_free_slots(client.bot, sessionmaker, KYIV, slot - timedelta(minutes=10))
        return _sent_to(client.transport.calls, STOKER)

    # One column off, the other still warns; back on, the skipped one is warned about
    assert ("🔕 12:00", "mg:al:1:12") in buttons_of(await client.click(ADMIN_ID, "mg:al:1:12"))
    text = await warned(12)
    assert "Котел 4,4б" in text and "Котел 2а" not in text
    assert ("🔔 12:00", "mg:al:1:12") in buttons_of(await client.click(ADMIN_ID, "mg:al:1:12"))
    text = await warned(12)
    assert "Котел 2а" in text and "Котел 4,4б" not in text

    # Both off: silence; the quiet hour can be switched on
    await client.click(ADMIN_ID, "mg:al:1:18")
    await client.click(ADMIN_ID, "mg:al:2:18")
    assert await warned(18) == ""
    await client.click(ADMIN_ID, "mg:al:1:6")
    text = await warned(6)
    assert "Котел 2а" in text and "Котел 4,4б" not in text


async def test_schedule_simultaneous_taps(client, sessionmaker):
    """Two people tap the same free slot at once: exactly one gets it."""
    import asyncio

    slots, _ = await _schedule_setup(client)
    people = [u for u in await _all(sessionmaker, User) if u.tg_id in (STOKER, STOKER2)]

    async def tap(user):
        async with sessionmaker() as session:
            return await schedule.take(session, 1, slots[2], user, None)

    results = await asyncio.gather(*(tap(u) for u in people), return_exceptions=True)
    assert sorted(type(r).__name__ for r in results) == ["NoneType", "ScheduleChanged"]
    assert len(await _all(sessionmaker, ShiftBooking)) == 1
