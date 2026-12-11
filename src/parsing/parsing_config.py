"""Shared constants and compiled patterns for the parsing layer.

This module is intentionally declarative: it holds the vocabulary and the
grammar used by the parsers, but no parsing functions. Runtime data that can
change (currency symbols and rates) lives in ``config/currencies.yml``.
"""

import re
from decimal import Decimal

# Shared status vocabulary. Revenue and date parsers use different subsets, but
# VALID/MISSING are common and live here once.
VALID = "VALID"
MISSING = "MISSING"
INVALID = "INVALID"
UNKNOWN = "UNKNOWN"
NOT_AVAILABLE = "NOT_AVAILABLE"
NOT_DISCLOSED = "NOT_DISCLOSED"
PARSE_ERROR = "PARSE_ERROR"

# English month names, so parsing does not depend on the OS locale.
MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

# Revenue grammar: suffix/word multipliers and the amount/range patterns.
MULTIPLIERS = {
    "K": Decimal("1000"),
    "M": Decimal("1000000"),
    "B": Decimal("1000000000"),
    "T": Decimal("1000000000000"),
    "THOUSAND": Decimal("1000"),
    "MILLION": Decimal("1000000"),
    "BILLION": Decimal("1000000000"),
    "TRILLION": Decimal("1000000000000"),
}

NUMBER_PATTERN = re.compile(
    r"^(?P<number>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<suffix>[KMBT])?\s*"
    r"(?P<word>thousand|million|billion|trillion)?\s*"
    r"(?P<code>[A-Za-z]{3})?$",
    re.IGNORECASE,
)
RANGE_SEPARATOR = re.compile(r"\s*(?:-|–|—)\s*|\s+to\s+", re.IGNORECASE)

# Date grammar: one pattern per family.
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ISO_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T")
DAY_MONTH_YEAR = re.compile(r"^(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})$")
MONTH_DAY_YEAR = re.compile(r"^([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})$")
NUMERIC_DASH = re.compile(r"^(\d{1,2})-(\d{1,2})-(\d{4})$")
NUMERIC_SLASH = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
