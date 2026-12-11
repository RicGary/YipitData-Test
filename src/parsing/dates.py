"""Parse the messy ``published_date`` column into normalized dates.

Numeric dates are resolved in two steps:

1. Feasibility: if one component is greater than 12, only one order is valid
   (``23-08-2023`` is D-M-Y; ``01-23-2023`` is M-D-Y).
2. Convention: when both components are <= 12, ``-`` means D-M-Y (EU) and
   ``/`` means M-D-Y (US). Those rows are flagged as ambiguous.

Month names are parsed with an explicit English map so the result does not
depend on the process locale. The original string is kept by the caller.
"""

from datetime import date
from typing import NamedTuple

from src.parsing.parsing_config import (
    DAY_MONTH_YEAR,
    INVALID,
    ISO_DATE,
    ISO_TIMESTAMP,
    MISSING,
    MONTH_DAY_YEAR,
    MONTHS,
    NUMERIC_DASH,
    NUMERIC_SLASH,
    VALID,
)


class ParsedDate(NamedTuple):
    status: str
    date: date | None
    year: int | None
    quarter: int | None
    month: int | None
    ambiguous: bool
    format: str | None


def parse_date(raw):
    """Return a validated date plus year/quarter/month and audit flags."""
    if raw is None:
        return _empty(MISSING)

    text = str(raw).strip()
    if not text:
        return _empty(MISSING)

    if ISO_DATE.fullmatch(text):
        return _from_iso(text, "ISO")

    if ISO_TIMESTAMP.match(text):
        return _from_iso(text[:10], "ISO_TIMESTAMP")

    match = DAY_MONTH_YEAR.fullmatch(text)
    if match:
        day, month_name, year = match.groups()
        return _from_parts(year, month_name, day, "D_MON_Y", False)

    match = MONTH_DAY_YEAR.fullmatch(text)
    if match:
        month_name, day, year = match.groups()
        return _from_parts(year, month_name, day, "MONTH_D_Y", False)

    match = NUMERIC_DASH.fullmatch(text)
    if match:
        return _from_numeric(match.groups(), "NUMERIC_DASH", dash=True)

    match = NUMERIC_SLASH.fullmatch(text)
    if match:
        return _from_numeric(match.groups(), "NUMERIC_SLASH", dash=False)

    return _empty(INVALID)


def _from_iso(text, fmt):
    try:
        value = date.fromisoformat(text)
    except ValueError:
        return _empty(INVALID)
    return _ok(value, fmt, False)


def _from_parts(year, month_name, day, fmt, ambiguous):
    month = MONTHS.get(month_name.lower())
    if month is None:
        return _empty(INVALID)
    return _make(int(year), month, int(day), fmt, ambiguous)


def _from_numeric(parts, fmt, dash):
    first, second, year = (int(part) for part in parts)

    if first > 12 and second > 12:
        return _empty(INVALID)

    ambiguous = False
    if first > 12:
        day, month = first, second
    elif second > 12:
        day, month = second, first
    else:
        ambiguous = True
        if dash:
            day, month = first, second
        else:
            month, day = first, second

    return _make(year, month, day, fmt, ambiguous)


def _make(year, month, day, fmt, ambiguous):
    try:
        value = date(year, month, day)
    except ValueError:
        return _empty(INVALID)
    return _ok(value, fmt, ambiguous)


def _ok(value, fmt, ambiguous):
    quarter = (value.month - 1) // 3 + 1
    return ParsedDate(
        VALID, value, value.year, quarter, value.month, ambiguous, fmt
    )


def _empty(status):
    return ParsedDate(status, None, None, None, None, False, None)
