"""XLSX report builders."""

from __future__ import annotations

import io
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from . import texts
from .models import Boiler, House, Load, Premise
from .periods import Period
from .services.stats import BoilerTotal

_BOLD = Font(bold=True)


def _header(sheet, row: int, titles: list[str]) -> None:
    for col, title in enumerate(titles, start=1):
        cell = sheet.cell(row=row, column=col, value=title)
        cell.font = _BOLD
        sheet.column_dimensions[get_column_letter(col)].width = max(14, len(title) + 2)


def _append_header(sheet, titles: list[str]) -> None:
    """Append a bold header row below whatever the sheet already has."""
    sheet.append(titles)
    row = sheet.max_row
    for col, title in enumerate(titles, start=1):
        sheet.cell(row=row, column=col).font = _BOLD
        letter = get_column_letter(col)
        width = sheet.column_dimensions[letter].width or 0
        sheet.column_dimensions[letter].width = max(width, 14, len(title) + 2)


def _dump(book: Workbook) -> bytes:
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


# The "by day" sheet is a fixed grid: every day of the period is split into
# slots of SLOT_HOURS hours; a load goes to the slot its local time falls into.
SLOT_HOURS = 6
_BOILER_FILLS = ("D9D2E9", "CFE2F3", "F4CCCC")
_DATETIME_FORMAT = r"d\.m\.yyyy\ hh:mm:ss"
_GRID_FIRST_ROW = 4


def slot_start(moment: datetime) -> datetime:
    """Start of the grid slot a naive local datetime belongs to."""
    return moment.replace(
        hour=moment.hour - moment.hour % SLOT_HOURS, minute=0, second=0, microsecond=0
    )


def _fill_grid(sheet, boilers: list[Boiler], loads: list[Load], days: list[date], tz: ZoneInfo) -> None:
    columns = {boiler.id: index for index, boiler in enumerate(boilers, start=2)}
    total_column = len(boilers) + 2

    cells: dict[tuple[datetime, int], Decimal] = {}
    for load in loads:
        key = (slot_start(load.loaded_at.astimezone(tz).replace(tzinfo=None)), load.boiler_id)
        cells[key] = cells.get(key, Decimal(0)) + load.kg

    # Header: one coloured column per boiler, then the grand total
    for boiler in boilers:
        cell = sheet.cell(row=1, column=columns[boiler.id], value=texts.xlsx_boiler(boiler))
        cell.font = _BOLD
        color = _BOILER_FILLS[(columns[boiler.id] - 2) % len(_BOILER_FILLS)]
        cell.fill = PatternFill("solid", fgColor=color)
    sheet.cell(row=1, column=total_column, value=texts.XLSX_GRAND_TOTAL).font = _BOLD

    row = _GRID_FIRST_ROW
    for day in days:
        for hour in range(0, 24, SLOT_HOURS):
            slot = datetime.combine(day, time(hour))
            stamp = sheet.cell(row=row, column=1, value=slot)
            stamp.number_format = _DATETIME_FORMAT
            for boiler in boilers:
                kg = cells.get((slot, boiler.id))
                if kg is not None:
                    sheet.cell(row=row, column=columns[boiler.id], value=float(kg))
            row += 1
        row += 1  # blank line between days
    last_row = max(row - 2, _GRID_FIRST_ROW)

    # Totals row with live formulas, so manual edits in the sheet are re-summed
    sheet.cell(row=2, column=1, value=texts.XLSX_GRAND_TOTAL).font = _BOLD
    for column in columns.values():
        letter = get_column_letter(column)
        cell = sheet.cell(row=2, column=column, value=f"=SUM({letter}{_GRID_FIRST_ROW}:{letter}{last_row})")
        cell.font = _BOLD
    first, last = get_column_letter(2), get_column_letter(total_column - 1)
    sheet.cell(row=2, column=total_column, value=f"=SUM({first}2:{last}2)").font = _BOLD

    sheet.column_dimensions["A"].width = 27
    for column in range(2, total_column + 1):
        sheet.column_dimensions[get_column_letter(column)].width = 12
    sheet.freeze_panes = "B3"


def month_workbook(
    period: Period,
    totals: list[BoilerTotal],
    loads: list[Load],
    costs,
    tz: ZoneInfo,
    last_day: date,
) -> bytes:
    """Summary sheet plus the slot grid for every day up to last_day."""
    book = Workbook()
    summary = book.active
    summary.title = texts.XLSX_SUMMARY_SHEET
    summary.append([texts.XLSX_PERIOD, texts.fmt_period(period)])
    summary.append([])

    # Top block: how much was burnt at which price (None = no stock entered yet)
    if costs is not None:
        _append_header(summary, texts.XLSX_PRICES_HEADER)
        for price, kg in costs.by_price:
            tonnes = kg / Decimal(1000)
            summary.append([float(price), float(tonnes), round(float(tonnes * price), 2)])
        if costs.unpriced_kg > 0:
            summary.append([texts.XLSX_UNPRICED, float(costs.unpriced_kg / Decimal(1000)), None])
        summary.append([texts.XLSX_TOTAL, None, float(costs.total)])
        summary.append([])

    # Boilers: kilograms and the share of the cost (spread by kilograms burnt)
    _append_header(summary, texts.XLSX_SUMMARY_HEADER)
    for total in totals:
        share = costs.by_boiler.get(total.boiler.id, Decimal(0)) if costs is not None else None
        summary.append(
            [
                texts.house_label(total.boiler.code),
                float(total.kg),
                float(share) if share is not None else None,
            ]
        )

    days = [
        period.first_day + timedelta(days=offset)
        for offset in range((min(last_day, period.last_day) - period.first_day).days + 1)
    ]
    grid = book.create_sheet(texts.XLSX_DAILY_SHEET)
    _fill_grid(grid, [t.boiler for t in totals], loads, days, tz)
    return _dump(book)


def premises_workbook(rows: list[tuple[House, list[Premise]]]) -> bytes:
    """Export in the very format the import accepts, so it works as a template."""
    book = Workbook()
    sheet = book.active
    sheet.title = texts.XLSX_PREMISES_SHEET
    _header(sheet, 1, texts.XLSX_PREMISES_IMPORT_HEADER)
    for house, units in rows:
        for unit in units:
            sheet.append(
                [
                    texts.house_label(house.code),
                    unit.name,
                    float(unit.area),
                    texts.yes_no(unit.is_residential),
                ]
            )
        if house.total_area:
            sheet.append([texts.house_label(house.code), "*", float(house.total_area), ""])
    sheet.freeze_panes = "A2"
    return _dump(book)
