"""Reporting periods expressed as half-open [start, end) aware datetimes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Period:
    start: datetime
    end: datetime  # exclusive

    @property
    def first_day(self) -> date:
        return self.start.date()

    @property
    def last_day(self) -> date:
        return (self.end - timedelta(seconds=1)).date()

    @property
    def is_single_day(self) -> bool:
        return self.first_day == self.last_day


def _midnight(day: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tzinfo=tz)


def from_dates(first: date, last: date, tz: ZoneInfo) -> Period:
    return Period(_midnight(first, tz), _midnight(last + timedelta(days=1), tz))


def today(tz: ZoneInfo, now: datetime | None = None) -> Period:
    day = (now or datetime.now(tz)).astimezone(tz).date()
    return from_dates(day, day, tz)


def month(tz: ZoneInfo, offset: int = 0, now: datetime | None = None) -> Period:
    """Calendar month; offset=0 is the current one, -1 the previous one."""
    day = (now or datetime.now(tz)).astimezone(tz).date()
    index = day.year * 12 + (day.month - 1) + offset
    year, mon = divmod(index, 12)
    first = date(year, mon + 1, 1)
    next_year, next_mon = divmod(index + 1, 12)
    next_first = date(next_year, next_mon + 1, 1)
    return Period(_midnight(first, tz), _midnight(next_first, tz))


_DATE_RE = re.compile(r"(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?")


def parse_period(text: str, tz: ZoneInfo, now: datetime | None = None) -> Period:
    """Parse "DD.MM.YYYY-DD.MM.YYYY" (year optional) or a single date.

    Raises ValueError on malformed input or when the range is reversed.
    """
    current_year = (now or datetime.now(tz)).astimezone(tz).year
    found = _DATE_RE.findall(text)
    leftovers = _DATE_RE.sub("", text).strip(" \t-‐‑‒–—―")
    if not found or len(found) > 2 or leftovers:
        raise ValueError("bad period format")
    days = []
    for d, m, y in found:
        year = int(y) if y else current_year
        if year < 100:
            year += 2000
        days.append(date(year, int(m), int(d)))
    first, last = days[0], days[-1]
    if last < first:
        raise ValueError("period end is before its start")
    return from_dates(first, last, tz)
