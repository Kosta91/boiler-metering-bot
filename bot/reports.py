"""XLSX report builders."""

from __future__ import annotations

import io
from datetime import date, datetime, timedelta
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


_BOILER_FILLS = ("D9D2E9", "CFE2F3", "F4CCCC")
_DATETIME_FORMAT = r"dd\.mm\.yyyy\ hh:mm"
_DATE_FORMAT = r"dd\.mm\.yyyy"
_GRID_FIRST_ROW = 4


def _fill_grid(sheet, boilers: list[Boiler], loads: list[Load], days: list[date], tz: ZoneInfo) -> None:
    """One row per load with its real local time; a day without loads is one dated row."""
    columns = {boiler.id: index for index, boiler in enumerate(boilers, start=2)}
    total_column = len(boilers) + 2

    by_day: dict[date, list[tuple[datetime, Load]]] = {}
    for load in sorted(loads, key=lambda item: item.loaded_at):
        # Excel has no time zones: local wall-clock time, to the minute as displayed
        moment = load.loaded_at.astimezone(tz).replace(tzinfo=None, second=0, microsecond=0)
        by_day.setdefault(moment.date(), []).append((moment, load))

    # Header: one coloured column per boiler, then the grand total
    for boiler in boilers:
        cell = sheet.cell(row=1, column=columns[boiler.id], value=texts.xlsx_boiler(boiler))
        cell.font = _BOLD
        color = _BOILER_FILLS[(columns[boiler.id] - 2) % len(_BOILER_FILLS)]
        cell.fill = PatternFill("solid", fgColor=color)
    sheet.cell(row=1, column=total_column, value=texts.XLSX_GRAND_TOTAL).font = _BOLD

    row = _GRID_FIRST_ROW
    for day in days:
        day_loads = by_day.get(day, [])
        for moment, load in day_loads:
            sheet.cell(row=row, column=1, value=moment).number_format = _DATETIME_FORMAT
            sheet.cell(row=row, column=columns[load.boiler_id], value=float(load.kg))
            row += 1
        if not day_loads:
            sheet.cell(row=row, column=1, value=day).number_format = _DATE_FORMAT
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
    """Summary sheet plus the list of loads for every day up to last_day."""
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
