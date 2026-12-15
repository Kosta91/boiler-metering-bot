"""Pure unit tests: no database, no network."""

import io
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from openpyxl import Workbook, load_workbook

from bot import periods, reports, texts
from bot.config import load_settings, parse_admins
from bot.models import LoadNorm
from bot.parsing import ParseError, normalize_code, parse_kg, parse_load
from bot.services import norms, premises, stock

MAX = Decimal("100")
KYIV = ZoneInfo("Europe/Kyiv")


@pytest.mark.parametrize(
    ("text", "boiler", "kg"),
    [
        ("2а-40", "2А", "40"),  # Cyrillic letter
        ("2А-40", "2А", "40"),  # Cyrillic capital letter
        ("2a-40", "2А", "40"),  # Latin letter
        ("2A-40", "2А", "40"),  # Latin capital letter
        ("2 а-40", "2А", "40"),  # space inside the name
        ("4Б-25 КГ", "4Б", "25"),  # capital letter and capital unit
        ("4Б - 35,5", "4Б", "35.5"),
        ("4-30", "4", "30"),
        ("4б-25кг", "4Б", "25"),
        ("4B – 25 kg", "4Б", "25"),  # en dash
        ("  4 30 ", "4", "30"),
        ("2а:90", "2А", "90"),
        ("4=100", "4", "100"),
        # Whether a boiler with this name exists is decided by the registry
        ("2б-40", "2Б", "40"),
        ("9-40", "9", "40"),
        ("котёл1-40", "КОТЁЛ1", "40"),
    ],
)
def test_parse_load_ok(text, boiler, kg):
    parsed = parse_load(text, MAX)
    assert parsed.boiler_code == boiler
    assert parsed.kg == Decimal(kg)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("hello", ParseError.FORMAT),
        ("240", ParseError.FORMAT),
        ("25 кг", ParseError.FORMAT),
        ("2а-", ParseError.FORMAT),
        ("2а-abc", ParseError.FORMAT),
        ("2а-40-50", ParseError.FORMAT),
        ("w1-40", ParseError.BOILER),  # letters outside the supported alphabets
        ("кочегарка123-40", ParseError.BOILER),  # name is too long
        ("4-0", ParseError.AMOUNT),
        ("4-101", ParseError.TOO_MUCH),
        ("4-100,1", ParseError.TOO_MUCH),
        ("2а-400", ParseError.TOO_MUCH),
    ],
)
def test_parse_load_errors(text, reason):
    with pytest.raises(ParseError) as info:
        parse_load(text, MAX)
    assert info.value.reason == reason


def test_parse_kg_and_names():
    assert parse_kg(" 40,5 кг", MAX) == Decimal("40.5")
    with pytest.raises(ParseError):
        parse_kg("-5", MAX)
    with pytest.raises(ParseError):
        parse_kg("nan", MAX)
    # One canonical form regardless of case, alphabet and spaces
    assert {normalize_code(v) for v in ("2a", "2A", "2а", "2А", " 2 а ")} == {"2А"}
    assert normalize_code("4b") == normalize_code("4Б") == "4Б"
    assert normalize_code("12") == "12"
    for bad in ("", " ", "2a-b", "2/3", "x" * 9, "w1", "дом 12 корпус"):
        assert normalize_code(bad) is None


def test_admins_and_settings():
    assert parse_admins("1; 2;;3") == frozenset({1, 2, 3})
    with pytest.raises(ValueError):
        parse_admins("1;abc")
    settings = load_settings(
        {"BOT_TOKEN": "t", "ADMINS": "7", "POSTGRES_PASSWORD": "p", "POSTGRES_HOST": "h"}
    )
    assert settings.admins == frozenset({7})
    assert settings.max_load_kg == Decimal("100")
    assert settings.database_url == "postgresql+asyncpg://boiler:p@h:5432/boiler"
    with pytest.raises(RuntimeError):
        load_settings({})


def test_periods():
    now = datetime(2026, 12, 14, 9, 30, tzinfo=KYIV)
    today = periods.today(KYIV, now)
    assert today.first_day == today.last_day == date(2026, 12, 14)
    current = periods.month(KYIV, 0, now)
    assert (current.first_day, current.last_day) == (date(2026, 12, 1), date(2026, 12, 31))
    previous = periods.month(KYIV, -1, datetime(2027, 1, 5, tzinfo=KYIV))
    assert (previous.first_day, previous.last_day) == (date(2026, 12, 1), date(2026, 12, 31))

    custom = periods.parse_period("01.12.2026-14.12.2026", KYIV, now)
    assert (custom.first_day, custom.last_day) == (date(2026, 12, 1), date(2026, 12, 14))
    short = periods.parse_period("1.12 – 5.12", KYIV, now)
    assert (short.first_day, short.last_day) == (date(2026, 12, 1), date(2026, 12, 5))
    single = periods.parse_period("03.12.26", KYIV, now)
    assert single.is_single_day and single.first_day == date(2026, 12, 3)
    for bad in ("", "soon", "14.12.2026-01.12.2026", "32.12.2026", "1.12-2.12-3.12", "1.12 x"):
        with pytest.raises(ValueError):
            periods.parse_period(bad, KYIV, now)


def test_premises_csv():
    text = (
        "\ufeffдом;название;площадь;жилое\n"
        "2а;кв. 1;45,6\n2б;кв. 12;60;да\n2Б;Магазин;80,5;нет\n4;office;10;0\n4;*;1500.5\n\n"
    )
    rows = premises.parse_csv(text)
    assert [(r.house_code, r.name, r.area, r.is_residential) for r in rows] == [
        ("2А", "кв. 1", Decimal("45.60"), True),
        ("2Б", "кв. 12", Decimal("60.00"), True),
        ("2Б", "Магазин", Decimal("80.50"), False),
        ("4", "office", Decimal("10.00"), False),
        ("4", "*", Decimal("1500.50"), True),
    ]
    assert premises.parse_csv("4B,7,33.3")[0].house_code == "4Б"
    # Row numbers are kept for errors reported when the table is applied
    assert [r.line for r in rows] == [2, 3, 4, 5, 6]
    with pytest.raises(premises.TableFormatError) as info:
        premises.parse_csv("2a;1;45\n2/3;1;45")
    assert info.value.line == 2
    for bad in ("2a;1;zero", "house;name;area\n", "2a;1;45;maybe", "2a;;45", "2a;" + "x" * 65 + ";45"):
        with pytest.raises(premises.TableFormatError):
            premises.parse_csv(bad)


def test_premise_validation_and_order():
    assert premises.clean_name("  кв.   12 ") == "кв. 12"
    assert premises.parse_area(" 1 045,678 ") == Decimal("1045.68")
    for bad in ("", "-1", "0", "abc", "nan", "0.001"):
        with pytest.raises(premises.PremiseError):
            premises.parse_area(bad)
    with pytest.raises(premises.PremiseError):
        premises.clean_name("   ")
    units = [
        SimpleNamespace(name="кв. 10", is_residential=True),
        SimpleNamespace(name="Магазин", is_residential=False),
        SimpleNamespace(name="кв. 2", is_residential=True),
    ]
    assert [u.name for u in sorted(units, key=premises.sort_key)] == ["кв. 2", "кв. 10", "Магазин"]


def test_norm_rows():
    assert norms.parse_row("-10 -5 30 40") == (Decimal("-10.0"), Decimal("-5.0"), Decimal("30.0"), Decimal("40.0"))
    assert norms.parse_row("* −15; 50,5 60") == (None, Decimal("-15.0"), Decimal("50.5"), Decimal("60.0"))
    assert norms.parse_row("5 * 10 10")[1] is None
    for bad, reason in (
        ("", norms.NormError.FORMAT),
        ("1 2 3", norms.NormError.FORMAT),
        ("a b c d", norms.NormError.FORMAT),
        ("nan 2 3 4", norms.NormError.FORMAT),
        ("5 5 10 20", norms.NormError.RANGE),
        ("-5 -10 10 20", norms.NormError.RANGE),
        ("-10 -5 40 30", norms.NormError.RANGE),
    ):
        with pytest.raises(norms.NormError) as info:
            norms.parse_row(bad)
        assert info.value.reason == reason

    norm = LoadNorm(temp_from=Decimal("-10"), temp_to=Decimal("-5"), kg_min=Decimal("30"), kg_max=Decimal("40"))
    assert norms.matches(norm, Decimal("-10")) and norms.matches(norm, Decimal("-5.1"))
    assert not norms.matches(norm, Decimal("-5")) and not norms.matches(norm, Decimal("-10.1"))
    assert norms.within(norm, Decimal("30")) and norms.within(norm, Decimal("40"))
    assert not norms.within(norm, Decimal("40.5")) and not norms.within(norm, Decimal("29.9"))
    open_low = LoadNorm(temp_from=None, temp_to=Decimal("-15"), kg_min=Decimal("50"), kg_max=Decimal("60"))
    assert norms.matches(open_low, Decimal("-30")) and not norms.matches(open_low, Decimal("-15"))


def test_premises_xlsx():
    book = Workbook()
    sheet = book.active
    sheet.append(["Дом", "Название", "Площадь, м²", "Жилое"])
    sheet.append(["2А", 12, 45.6, "да"])  # numeric premise name and area cells
    sheet.append(["2б", "Магазин", "80,5", "нет"])
    sheet.append([4, "офис", 10, False])  # numeric house, boolean flag
    sheet.append([None, None, None, None])
    sheet.append(["4Б", "*", 1250, None])
    buffer = io.BytesIO()
    book.save(buffer)
    data = buffer.getvalue()

    assert premises.is_xlsx(data) and not premises.is_xlsx(b"2a;1;45")
    rows = premises.parse_xlsx(data)
    assert [(r.house_code, r.name, r.area, r.is_residential) for r in rows] == [
        ("2А", "12", Decimal("45.60"), True),
        ("2Б", "Магазин", Decimal("80.50"), False),
        ("4", "офис", Decimal("10.00"), False),
        ("4Б", "*", Decimal("1250.00"), True),
    ]
    with pytest.raises(premises.TableFormatError):
        premises.parse_xlsx(b"PK\x03\x04 definitely not a workbook")


def test_norm_range_is_shown_in_whole_degrees():
    def shown(temp_from, temp_to):
        norm = LoadNorm(
            temp_from=None if temp_from is None else Decimal(temp_from),
            temp_to=None if temp_to is None else Decimal(temp_to),
            kg_min=Decimal(1),
            kg_max=Decimal(1),
        )
        return texts.norm_range(norm)

    assert shown(None, "-9.5") == "−10°C и ниже"
    assert shown("-9.5", "-4.5") == "−9…−5°C"
    assert shown("-4.5", "5") == "−4…+4°C"
    assert shown("5", None) == "+5°C и выше"
    assert shown("-0.5", "0.5") == "0…0°C"
    assert shown(None, None) == "при любой температуре"


def test_month_workbook_grid():
    boilers = [
        SimpleNamespace(id=1, code="2А", houses=[SimpleNamespace(code="2А"), SimpleNamespace(code="2Б")]),
        SimpleNamespace(id=2, code="4", houses=[SimpleNamespace(code="4")]),
        SimpleNamespace(id=3, code="4Б", houses=[SimpleNamespace(code="4Б")]),
    ]

    def load(boiler_id, day, hour, minute, kg):
        moment = datetime(2026, 12, day, hour, minute, tzinfo=KYIV)
        return SimpleNamespace(boiler_id=boiler_id, kg=Decimal(kg), loaded_at=moment.astimezone(timezone.utc))

    loads = [
        load(1, 13, 12, 0, "40"), load(2, 13, 12, 5, "60"), load(3, 13, 17, 59, "60"),
        load(1, 14, 10, 15, "50"),             # shown at its real time
        load(1, 14, 23, 59, "30.5"), load(1, 14, 18, 0, "20"),  # every load has its own row
        load(2, 15, 0, 0, "10"),               # midnight belongs to the new day
    ]
    totals = [SimpleNamespace(boiler=b, kg=Decimal(0)) for b in boilers]
    period = periods.month(KYIV, 0, datetime(2026, 12, 15, 9, 0, tzinfo=KYIV))
    data = reports.month_workbook(period, totals, loads, None, KYIV)
    sheet = load_workbook(io.BytesIO(data))[texts.XLSX_DAILY_SHEET]

    assert [c.value for c in sheet[1]] == [None, "Котел 2а", "Котел 4", "Котел 4б", "ВСЕГО"]
    assert [c.fill.fgColor.rgb for c in sheet[1][1:4]] == ["00D9D2E9", "00CFE2F3", "00F4CCCC"]
    # 7 loads of 3 days with blank lines between the days; other days are left out
    last = 3 + 7 + 2
    assert sheet.max_row == last
    assert [c.value for c in sheet[2]] == [
        "ВСЕГО", f"=SUM(B4:B{last})", f"=SUM(C4:C{last})", f"=SUM(D4:D{last})", "=SUM(B2:D2)"
    ]
    assert all(c.value is None for c in sheet[3])

    rows = [[c.value for c in row[:4]] for row in sheet.iter_rows(min_row=4)]
    assert rows == [
        [datetime(2026, 12, 13, 12, 0), 40, None, None],
        [datetime(2026, 12, 13, 12, 5), None, 60, None],
        [datetime(2026, 12, 13, 17, 59), None, None, 60],
        [None] * 4,
        [datetime(2026, 12, 14, 10, 15), 50, None, None],
        [datetime(2026, 12, 14, 18, 0), 20, None, None],
        [datetime(2026, 12, 14, 23, 59), 30.5, None, None],
        [None] * 4,
        [datetime(2026, 12, 15, 0, 0), None, 10, None],
    ]
    assert sheet["A4"].number_format == sheet[f"A{last}"].number_format == r"dd\.mm\.yyyy\ hh:mm"
    # Nothing burnt: just the header and the totals
    november = periods.month(KYIV, -1, datetime(2026, 12, 15, 9, 0, tzinfo=KYIV))
    full = load_workbook(io.BytesIO(reports.month_workbook(november, totals, [], None, KYIV)))
    assert full[texts.XLSX_DAILY_SHEET].max_row == 2


def test_premises_wide_layout():
    book = Workbook()
    sheet = book.active
    sheet.append(["Дом 2а", None, "Дом 2б", None, "Дом 4", None, "дом 4Б", None])
    sheet.append(["Квартира", "Площадь"] * 4)
    sheet.append([1, "40,5", 1, "30,5", 1, "33,3", 1, 33.3])
    sheet.append([2, "50,2", 2, 35, "НП-1", "70,4", "нп-1", "120,6"])
    sheet.append(["НП-1", "150,9", None, None, None, None, "*", 400])
    buffer = io.BytesIO()
    book.save(buffer)
    rows = premises.parse_xlsx(buffer.getvalue())
    assert [(r.house_code, r.name, r.area, r.is_residential) for r in rows] == [
        ("2А", "кв. 1", Decimal("40.50"), True),
        ("2А", "кв. 2", Decimal("50.20"), True),
        ("2А", "НП-1", Decimal("150.90"), False),
        ("2Б", "кв. 1", Decimal("30.50"), True),
        ("2Б", "кв. 2", Decimal("35.00"), True),
        ("4", "кв. 1", Decimal("33.30"), True),
        ("4", "НП-1", Decimal("70.40"), False),
        ("4Б", "кв. 1", Decimal("33.30"), True),
        ("4Б", "нп-1", Decimal("120.60"), False),
        ("4Б", "*", Decimal("400.00"), True),
    ]
    # The same layout as CSV
    assert len(premises.parse_csv("Дом 2а;;Дом 4;\nКвартира;Площадь;Квартира;Площадь\n1;40,5;1;33,3\n")) == 2

    for bad, line in (
        ("Дом 2а;;Дом 4;\n1;40,5;70,4;\n", 2),   # a premise without an area
        ("Дом 2а;\n1;40,5\n1;50\n", 3),           # duplicate premise
        ("Дом 2а;\n1;abc\n", 2),                   # bad area
        ("Дом 2/3;\n1;10\n", 1),                   # bad house name
        ("Дом 2а;\nКвартира;Площадь\n", 1),        # no data
    ):
        with pytest.raises(premises.TableFormatError) as info:
            premises.parse_csv(bad)
        assert info.value.line == line, bad


def test_stock_fifo_and_average():
    batches = [(Decimal("9500"), Decimal("1.5")), (Decimal("10200.50"), Decimal("2")), (Decimal("9500"), Decimal("1"))]

    untouched = stock.summarize(batches, Decimal(0))
    # Batches with the same price are shown as one line
    assert untouched.groups == [(Decimal("9500"), Decimal("2.5")), (Decimal("10200.50"), Decimal("2"))]
    assert untouched.total_tonnes == Decimal("4.5") and untouched.shortage_tonnes == 0
    assert untouched.average_price == Decimal("9811.33")

    # The oldest batch goes first, whatever its price
    partly = stock.summarize(batches, Decimal("2000"))
    assert partly.groups == [(Decimal("9500"), Decimal("1")), (Decimal("10200.50"), Decimal("1.5"))]
    assert partly.average_price == Decimal("9920.30")

    empty = stock.summarize(batches, Decimal("4500"))
    assert (empty.groups, empty.total_tonnes, empty.average_price, empty.shortage_tonnes) == ([], 0, None, 0)
    over = stock.summarize(batches, Decimal("4750.5"))
    assert over.total_tonnes == 0 and over.shortage_tonnes == Decimal("0.2505") and over.tracked

    nothing = stock.summarize([], Decimal(0))
    assert not nothing.tracked and nothing.groups == []

    assert stock.parse_tonnes(" 5,5 ") == Decimal("5.500")
    assert stock.parse_tonnes("0.0015") == Decimal("0.002")
    assert stock.parse_price("9 500,5") == Decimal("9500.50")
    for bad in ("", "abc", "0", "-1", "nan", "inf", "0.0001", "10001"):
        with pytest.raises(stock.StockError):
            stock.parse_tonnes(bad)
    for bad in ("", "x", "0", "-5", "10000000"):
        with pytest.raises(stock.StockError):
            stock.parse_price(bad)
    assert texts.fmt_tonnes(Decimal("3.150")) == "3.15 т" and texts.fmt_tonnes(Decimal("2.000")) == "2 т"
    assert texts.fmt_price(Decimal("10200.50")) == "10 200.50 грн" and texts.fmt_price(Decimal("9500.00")) == "9 500 грн"


def test_loads_are_priced_by_the_earliest_deliveries():
    nine, ten = Decimal("9000"), Decimal("10000")
    batches = [(nine, Decimal("0.1")), (ten, Decimal("0.2"))]
    loads = [Decimal(kg) for kg in ("60", "60", "100", "80", "50")]
    priced = stock.price_loads(batches, loads)
    assert priced == [
        ([(nine, 60)], 0),
        ([(nine, 40), (ten, 20)], 0),   # the last 40 kg of the first batch, then the second
        ([(ten, 100)], 0),
        ([(ten, 80)], 0),               # exactly empties the second batch
        ([], Decimal("50")),            # nothing left: no price yet
    ]
    # Every kilogram of the stock is used exactly once
    used = {}
    for parts, _ in priced:
        for price, kg in parts:
            used[price] = used.get(price, 0) + kg
    assert used == {nine: 100, ten: 200}
    # A later delivery prices what was burnt beyond the stock
    eleven = Decimal("11000")
    assert stock.price_loads(batches + [(eleven, Decimal("1"))], loads)[-1] == ([(eleven, 50)], 0)
    assert stock.price_loads([], [Decimal("40")]) == [([], Decimal("40"))]
    assert stock.price_loads(batches, []) == []


def test_cost_is_shared_by_kilograms_to_the_cent():
    shares = stock.share_out(Decimal("100.00"), {1: Decimal(1), 2: Decimal(1), 3: Decimal(1)})
    assert sum(shares.values()) == Decimal("100.00")
    assert sorted(shares.values()) == [Decimal("33.33"), Decimal("33.33"), Decimal("33.34")]
    assert stock.share_out(Decimal("2850"), {1: Decimal(300), 2: Decimal(100), 3: Decimal(0)}) == {
        1: Decimal("2137.50"), 2: Decimal("712.50"), 3: Decimal("0.00")
    }
    assert stock.share_out(Decimal("10"), {}) == {}
    assert stock.share_out(Decimal("10"), {1: Decimal(0)}) == {1: Decimal(0)}


def test_stock_message_layout():
    two = stock.summarize([(Decimal("11300"), Decimal("20")), (Decimal("12300"), Decimal("20"))], Decimal(0))
    assert texts.stock_summary(two) == (
        "Запасы брикетов:\n20т - 11300грн\n20т - 12300грн\n\nСредняя цена: 11 800 грн / тонна"
    )
    used_up = stock.summarize([(Decimal("11300"), Decimal("1"))], Decimal("1000"))
    assert texts.stock_summary(used_up) == "Запасы брикетов: 0т"
    assert texts.stock_summary(stock.summarize([], Decimal(0))) == texts.STOCK_EMPTY


async def test_health_check(tmp_path):
    import asyncio
    import os
    import time

    from bot import health

    beat = tmp_path / "beat"
    now = time.time()
    # No beat yet, a starting bot, garbage in the file: unhealthy, nothing to kill
    assert health.check(beat, now) == (False, None)
    health.write_beat(beat, health.STARTING)
    assert health.check(beat, now) == (False, None)
    beat.write_text("garbage")
    assert health.check(beat, now) == (False, None)
    # A fresh ready beat is healthy; once stale, the process that wrote it is to be killed
    health.write_beat(beat, health.READY)
    assert health.check(beat, now) == (True, None)
    assert health.check(beat, now + health.STALE_AFTER + 5) == (False, os.getpid())
    health.write_beat(beat, health.STARTING)
    assert health.check(beat, now + health.STALE_AFTER + 5) == (False, os.getpid())

    # The heartbeat task beats only while the probe succeeds
    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, _):
            return None

    class FakeBot:
        fail = False

        async def get_me(self):
            if self.fail:
                raise RuntimeError("no network")

    bot = FakeBot()
    beat.unlink()
    task = asyncio.create_task(health.heartbeat(bot, Session, beat, interval=0.01))
    await asyncio.sleep(0.05)
    assert health.check(beat, time.time()) == (True, None)
    bot.fail = True
    await asyncio.sleep(0.05)
    beat.unlink()
    await asyncio.sleep(0.05)
    assert not beat.exists()
    task.cancel()


def test_schedule_button_names():
    def user(id_, full_name, username=None):
        return SimpleNamespace(id=id_, full_name=full_name, username=username, phone=None, tg_id=id_)

    people = [user(1, "Юрий Петров"), user(2, "Иван Котов"), user(3, "иван Лис"), user(4, "", "nick"), user(5, "🔥 Олег")]
    # The same person holds several slots
    assert texts.short_names(people + people[:1]) == {
        1: "Юрий", 2: "Иван Котов", 3: "иван Лис", 4: "@nick", 5: "🔥 Олег"
    }
