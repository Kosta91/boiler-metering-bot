"""Premises of the houses: manual management and bulk import.

A table can be imported from an Excel workbook (.xlsx, first sheet; also what
Google Sheets exports) or from CSV (delimiter ";" or ","). Columns: house,
name, area[, residential]; the header row is optional. The residential column
defaults to "yes". A row whose name is "*" sets the explicit total area of the
house instead of a premise.

A "wide" sheet is understood as well: the first row holds house titles
("House 2A" / its Cyrillic spelling), each over a pair of columns
"premise, area"; the second row may hold column captions. There, a purely
numeric premise is an apartment, and a name starting with the non-residential
prefix is stored as non-residential.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import texts
from ..models import House, Premise
from ..parsing import normalize_code

HOUSE_TOTAL_MARK = "*"
MAX_NAME_LENGTH = 64
MAX_AREA = Decimal("100000")

# Accepted spellings of the residential flag in imported tables (lower case)
_YES = {"", "1", "+", "y", "yes", "true", "да", "жилое", "ж"}
_NO = {"0", "-", "n", "no", "false", "нет", "нежилое", "н"}


# Wide layout: title of a house block ("dom" / "budynok" / "house" + code)
_HOUSE_TITLE_RE = re.compile(
    r"^\s*(?:\u0434\u043e\u043c|\u0431\u0443\u0434\u0438\u043d\u043e\u043a|house)\s+(.+?)\s*$",
    re.IGNORECASE,
)
# Wide layout: names starting with these mark non-residential premises ("NP-1")
_NON_RESIDENTIAL_PREFIXES = ("\u043d\u043f", "np")


class PremiseError(ValueError):
    NAME = "name"
    AREA = "area"
    DUPLICATE = "duplicate"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class TableFormatError(ValueError):
    def __init__(self, line: int, reason: str) -> None:
        super().__init__(f"line {line}: {reason}")
        self.line = line
        self.reason = reason


class UnknownHouseError(TableFormatError):
    """The table refers to a house that is not in the registry."""

    def __init__(self, line: int, house: str, known: list[str]) -> None:
        super().__init__(line, f"house {house!r} is not in the registry")
        self.house = house
        self.known = known


@dataclass(frozen=True)
class TableRow:
    house_code: str
    name: str  # HOUSE_TOTAL_MARK for the house total
    area: Decimal
    is_residential: bool = True
    line: int = 0  # source row, for error messages


@dataclass(frozen=True)
class ImportResult:
    premises: int
    house_totals: int


# --- validation --------------------------------------------------------------
def clean_name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name or len(name) > MAX_NAME_LENGTH or name == HOUSE_TOTAL_MARK:
        raise PremiseError(PremiseError.NAME)
    return name


def parse_area(raw: str) -> Decimal:
    cleaned = re.sub(r"\s+", "", raw).replace(",", ".")
    try:
        area = Decimal(cleaned)
    except InvalidOperation:
        raise PremiseError(PremiseError.AREA) from None
    if not area.is_finite() or area <= 0 or area >= MAX_AREA:
        raise PremiseError(PremiseError.AREA)
    area = area.quantize(Decimal("0.01"))
    if area <= 0:
        raise PremiseError(PremiseError.AREA)
    return area


def sort_key(premise: Premise) -> tuple[int, int, str]:
    """Natural order: residential first, then by the number inside the name."""
    digits = re.search(r"\d+", premise.name)
    return (0 if premise.is_residential else 1, int(digits.group()) if digits else 0, premise.name)


# --- queries and changes -----------------------------------------------------
async def list_for_house(session: AsyncSession, house_id: int) -> list[Premise]:
    rows = (await session.scalars(select(Premise).where(Premise.house_id == house_id))).all()
    return sorted(rows, key=sort_key)


async def get(session: AsyncSession, premise_id: int) -> Premise | None:
    return await session.get(Premise, premise_id)


async def name_taken(session: AsyncSession, house_id: int, name: str, except_id: int | None) -> bool:
    stmt = select(Premise.id).where(Premise.house_id == house_id, Premise.name == name)
    found = await session.scalar(stmt)
    return found is not None and found != except_id


async def create(
    session: AsyncSession, house_id: int, name: str, area: Decimal, is_residential: bool
) -> Premise:
    if await name_taken(session, house_id, name, None):
        raise PremiseError(PremiseError.DUPLICATE)
    premise = Premise(house_id=house_id, name=name, area=area, is_residential=is_residential)
    session.add(premise)
    await session.commit()
    await session.refresh(premise)
    return premise


async def rename(session: AsyncSession, premise: Premise, name: str) -> None:
    if await name_taken(session, premise.house_id, name, premise.id):
        raise PremiseError(PremiseError.DUPLICATE)
    premise.name = name
    await session.commit()


async def set_area(session: AsyncSession, premise: Premise, area: Decimal) -> None:
    premise.area = area
    await session.commit()


async def toggle_residential(session: AsyncSession, premise: Premise) -> None:
    premise.is_residential = not premise.is_residential
    await session.commit()


async def delete(session: AsyncSession, premise: Premise) -> None:
    await session.delete(premise)
    await session.commit()


# --- table import --------------------------------------------------------------
def _looks_like_number(raw: str) -> bool:
    try:
        Decimal(raw.replace(",", ".").replace(" ", ""))
    except InvalidOperation:
        return False
    return True


def parse_csv(text: str) -> list[TableRow]:
    text = text.lstrip("\ufeff")
    first_line = text.splitlines()[0] if text.strip() else ""
    delimiter = ";" if first_line.count(";") >= first_line.count(",") else ","
    return parse_rows(list(csv.reader(io.StringIO(text), delimiter=delimiter)))


def _cell_text(value: object) -> str:
    """Render a spreadsheet cell the way a person would type it."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def parse_xlsx(data: bytes) -> list[TableRow]:
    """Parse the first sheet of an Excel workbook."""
    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = book.worksheets[0]
        raw_rows = [[_cell_text(v) for v in row] for row in sheet.iter_rows(values_only=True)]
    except Exception as exc:  # noqa: BLE001 - any failure means "not a workbook"
        raise TableFormatError(1, "not a readable .xlsx workbook") from exc
    return parse_rows(raw_rows)


def parse_rows(raw_rows: list[list[str]]) -> list[TableRow]:
    """Dispatch between the long and the wide layout."""
    header = next((row for row in raw_rows if any(str(c).strip() for c in row)), [])
    columns: dict[int, str] = {}
    for index, cell in enumerate(header):
        match = _HOUSE_TITLE_RE.match(str(cell))
        if not match:
            continue
        house = normalize_code(match.group(1))
        if house is None:
            raise TableFormatError(1, f"bad house name {str(cell).strip()!r}")
        columns[index] = house
    if columns:
        return parse_wide(raw_rows, columns)
    return parse_table(raw_rows)


def parse_wide(raw_rows: list[list[str]], columns: dict[int, str]) -> list[TableRow]:
    """Parse house blocks placed side by side; columns maps a column to its house."""
    found: dict[str, list[TableRow]] = {house: [] for house in columns.values()}
    title_seen = False
    for line_no, cells in enumerate(raw_rows, start=1):
        cells = [str(c).strip() for c in cells]
        if not any(cells):
            continue
        if not title_seen:
            title_seen = True  # the row with house titles
            continue
        for column, house in columns.items():
            name_raw = cells[column] if column < len(cells) else ""
            area_raw = cells[column + 1] if column + 1 < len(cells) else ""
            if not name_raw and not area_raw:
                continue
            if not _looks_like_number(area_raw) and not _looks_like_number(name_raw):
                continue  # column captions
            if not name_raw or not area_raw:
                raise TableFormatError(
                    line_no,
                    f"house {house}: premise and area must both be filled "
                    f"(got {name_raw!r} and {area_raw!r})",
                )
            try:
                area = parse_area(area_raw)
            except PremiseError:
                raise TableFormatError(line_no, f"house {house}: bad area {area_raw!r}") from None
            if name_raw == HOUSE_TOTAL_MARK:
                found[house].append(TableRow(house, HOUSE_TOTAL_MARK, area, line=line_no))
                continue
            if name_raw.isdigit():
                name, residential = texts.APARTMENT_NAME.format(number=name_raw), True
            else:
                try:
                    name = clean_name(name_raw)
                except PremiseError:
                    raise TableFormatError(line_no, f"bad premise name {name_raw!r}") from None
                residential = not name.lower().startswith(_NON_RESIDENTIAL_PREFIXES)
            if any(row.name == name for row in found[house]):
                raise TableFormatError(line_no, f"house {house}: duplicate premise {name!r}")
            found[house].append(TableRow(house, name, area, residential, line_no))
    rows = [row for house_rows in found.values() for row in house_rows]
    if not rows:
        raise TableFormatError(1, "no data rows")
    return rows


def is_xlsx(data: bytes) -> bool:
    return data[:4] == b"PK\x03\x04"


def parse_table(raw_rows: Iterable[list[str]]) -> list[TableRow]:
    """Parse the long layout: one premise per row."""
    rows: list[TableRow] = []
    first = True
    for line_no, cells in enumerate(raw_rows, start=1):
        cells = [c.strip() for c in cells]
        if not any(cells):
            continue
        if len(cells) < 3:
            raise TableFormatError(line_no, "expected columns: house, name, area[, residential]")
        house_raw, name_raw, area_raw = cells[:3]
        flag_raw = cells[3].lower() if len(cells) > 3 else ""
        # A non-numeric area on the first non-empty line means it is a header
        if first and not _looks_like_number(area_raw):
            first = False
            continue
        first = False
        house = normalize_code(house_raw)
        if house is None:
            raise TableFormatError(line_no, f"bad house name {house_raw!r}")
        try:
            area = parse_area(area_raw)
        except PremiseError:
            raise TableFormatError(line_no, f"bad area {area_raw!r}") from None
        if name_raw == HOUSE_TOTAL_MARK:
            rows.append(TableRow(house, HOUSE_TOTAL_MARK, area, line=line_no))
            continue
        try:
            name = clean_name(name_raw)
        except PremiseError:
            raise TableFormatError(line_no, f"bad premise name {name_raw!r}") from None
        if flag_raw in _YES:
            residential = True
        elif flag_raw in _NO:
            residential = False
        else:
            raise TableFormatError(line_no, f"bad residential flag {flag_raw!r}")
        rows.append(TableRow(house, name, area, residential, line_no))
    if not rows:
        raise TableFormatError(1, "no data rows")
    return rows


async def apply_table(session: AsyncSession, rows: list[TableRow]) -> ImportResult:
    """Upsert by (house, name); premises missing from the file are left untouched.

    Houses are never created here: a row for a house that is not in the
    registry rejects the whole table before anything is changed.
    """
    houses = {h.code: h for h in (await session.scalars(select(House))).all()}
    for row in rows:
        if row.house_code not in houses:
            raise UnknownHouseError(row.line, row.house_code, sorted(houses))
    existing = {
        (p.house_id, p.name): p for p in (await session.scalars(select(Premise))).all()
    }
    premises = totals = 0
    for row in rows:
        house = houses[row.house_code]
        if row.name == HOUSE_TOTAL_MARK:
            house.total_area = row.area
            totals += 1
            continue
        premise = existing.get((house.id, row.name))
        if premise is None:
            premise = Premise(house_id=house.id, name=row.name)
            session.add(premise)
            existing[(house.id, row.name)] = premise
        premise.area = row.area
        premise.is_residential = row.is_residential
        premises += 1
    await session.commit()
    return ImportResult(premises=premises, house_totals=totals)
