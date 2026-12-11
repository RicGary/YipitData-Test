"""Parse the messy ``revenue`` column into normalized USD ARR values.

Every valid value is treated as a reported ARR observation. Missing and
undisclosed values return a status and never a numeric value, so they cannot be
mistaken for real ARR. The raw string is kept by the caller for audit.

Currency symbols and conversion factors live in ``config/currencies.yml`` so a
new currency or a rate change is data, not code. Statuses, multipliers and the
number grammar live in ``parsing_config.py`` because they are parsing contracts.
"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import NamedTuple

from src.config import load_yaml
from src.parsing.parsing_config import (
    MISSING,
    MULTIPLIERS,
    NOT_AVAILABLE,
    NOT_DISCLOSED,
    NUMBER_PATTERN,
    PARSE_ERROR,
    RANGE_SEPARATOR,
    VALID,
)


class Currency(NamedTuple):
    code: str
    symbol: str | None
    multiply: Decimal | None
    divide: Decimal | None


class Revenue(NamedTuple):
    status: str
    usd: int | None
    currency: str | None
    fx_rate: float | None
    is_range: bool
    range_low_usd: int | None
    range_high_usd: int | None


def _load_currencies():
    raw = load_yaml("currencies.yml").get("currencies", {})
    currencies = {}
    symbols = {}

    for code, spec in raw.items():
        spec = spec or {}
        code = str(code).upper()
        multiply = spec.get("multiply")
        divide = spec.get("divide")

        if (multiply is None) == (divide is None):
            raise ValueError(f"{code}: configure exactly one of multiply/divide")
        if multiply is not None:
            multiply = Decimal(str(multiply))
            if multiply <= 0:
                raise ValueError(f"{code}: multiply must be positive")
        if divide is not None:
            divide = Decimal(str(divide))
            if divide <= 0:
                raise ValueError(f"{code}: divide must be positive")

        symbol = spec.get("symbol")
        if symbol is not None and not isinstance(symbol, str):
            raise ValueError(f"{code}: symbol must be a string or null")

        currencies[code] = Currency(code, symbol, multiply, divide)
        if symbol:
            if symbol in symbols:
                raise ValueError(f"duplicate currency symbol: {symbol}")
            symbols[symbol] = code

    if "USD" not in currencies:
        raise ValueError("USD must be configured as the default currency")

    return currencies, symbols


CURRENCIES, SYMBOLS = _load_currencies()
SYMBOL_ORDER = sorted(SYMBOLS, key=len, reverse=True)


def parse_revenue(raw):
    """Return a normalized USD ARR value plus parse/audit metadata."""
    if raw is None:
        return _empty(MISSING)

    text = str(raw).strip()
    normalized = " ".join(text.lower().split())

    if normalized in {"", "none", "null", "nan", "-", "--"}:
        return _empty(MISSING)
    if normalized in {"n/a", "na", "not available", "not-available"}:
        return _empty(NOT_AVAILABLE)
    if normalized in {"not disclosed", "undisclosed", "not-disclosed"}:
        return _empty(NOT_DISCLOSED)

    parts = RANGE_SEPARATOR.split(text)
    if any(not part.strip() for part in parts):
        return _empty(PARSE_ERROR)
    if len(parts) not in (1, 2):
        return _empty(PARSE_ERROR)

    try:
        parsed = [_parse_side(part) for part in parts]
    except (ValueError, InvalidOperation):
        return _empty(PARSE_ERROR)

    if len(parsed) == 1:
        amount, currency = parsed[0]
        currency = currency or "USD"
        if amount <= 0:
            return _empty(PARSE_ERROR)

        usd = _round(_to_usd(amount, currency))
        if usd <= 0:
            return _empty(PARSE_ERROR)
        return Revenue(
            VALID, usd, currency, _rate(currency), False, None, None
        )

    (low_amount, low_currency), (high_amount, high_currency) = parsed
    if low_currency and high_currency and low_currency != high_currency:
        return _empty(PARSE_ERROR)

    currency = low_currency or high_currency or "USD"
    if low_amount <= 0 or high_amount <= 0:
        return _empty(PARSE_ERROR)

    low_usd = _to_usd(low_amount, currency)
    high_usd = _to_usd(high_amount, currency)
    if low_usd > high_usd:
        low_usd, high_usd = high_usd, low_usd

    midpoint = _round((low_usd + high_usd) / 2)
    if midpoint <= 0:
        return _empty(PARSE_ERROR)
    return Revenue(
        VALID,
        midpoint,
        currency,
        _rate(currency),
        True,
        _round(low_usd),
        _round(high_usd),
    )


def _parse_side(text):
    """Parse one amount, returning (Decimal amount, currency or None)."""
    symbol_currencies = set()
    for symbol in SYMBOL_ORDER:
        if symbol in text:
            symbol_currencies.add(SYMBOLS[symbol])
            text = text.replace(symbol, " ")

    if len(symbol_currencies) > 1:
        raise ValueError("multiple currency symbols")

    match = NUMBER_PATTERN.fullmatch(text.strip())
    if not match:
        raise ValueError("unrecognized amount")

    suffix = match.group("suffix")
    word = match.group("word")
    if suffix and word:
        raise ValueError("multiple multipliers")

    multiplier = Decimal("1")
    if suffix or word:
        multiplier = MULTIPLIERS[(suffix or word).upper()]

    code = match.group("code")
    if code:
        code = code.upper()
        if code not in CURRENCIES:
            raise ValueError("unknown currency code")

    symbol_currency = next(iter(symbol_currencies), None)
    if symbol_currency and code and symbol_currency != code:
        raise ValueError("conflicting currency")

    number = Decimal(match.group("number").replace(",", ""))
    return number * multiplier, symbol_currency or code


def _to_usd(amount, currency):
    spec = CURRENCIES[currency]
    if spec.divide is not None:
        return amount / spec.divide
    return amount * spec.multiply


def _rate(currency):
    spec = CURRENCIES[currency]
    if spec.divide is not None:
        return float(Decimal("1") / spec.divide)
    return float(spec.multiply)


def _round(value):
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _empty(status):
    return Revenue(status, None, None, None, False, None, None)
