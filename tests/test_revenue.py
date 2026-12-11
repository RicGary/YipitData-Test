import csv
from collections import Counter
from pathlib import Path

import pytest

from src.config import SAMPLES_DIR
from src.parsing.revenue import (
    CURRENCIES,
    MISSING,
    NOT_AVAILABLE,
    NOT_DISCLOSED,
    PARSE_ERROR,
    SYMBOLS,
    VALID,
    parse_revenue,
)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("$340.0M", 340_000_000),
        ("$1.380B", 1_380_000_000),
        ("$5,200,000,000", 5_200_000_000),
        ("$0.135B", 135_000_000),
        ("$1.480 billion", 1_480_000_000),
        ("$455.0 million", 455_000_000),
        ("$1044.0 million", 1_044_000_000),
        ("$0.930 billion", 930_000_000),
        ("75000.0M USD", 75_000_000_000),
        ("1215.0M USD", 1_215_000_000),
        ("5.2B", 5_200_000_000),
        ("500M USD", 500_000_000),
        ("500M usd", 500_000_000),
        ("$0.250 billion", 250_000_000),
        ("$102.600 billion", 102_600_000_000),
        ("$1,647,000,000", 1_647_000_000),
        ("$102600.0M", 102_600_000_000),
        ("$0.045 billion", 45_000_000),
    ],
)
def test_parses_usd_formats(raw, expected) -> None:
    result = parse_revenue(raw)

    assert result.status == VALID
    assert result.usd == expected
    assert result.currency == "USD"
    assert result.fx_rate == pytest.approx(1.0)
    assert result.is_range is False
    assert result.range_low_usd is None
    assert result.range_high_usd is None


@pytest.mark.parametrize(
    "raw, expected, currency, rate",
    [
        ("£244,094,488", 310_000_000, "GBP", 1.27),
        ("£61,417,322,835", 78_000_000_000, "GBP", 1.27),
        ("€1,090,909,091", 1_200_000_000, "EUR", 1.1),
        ("€36,818,181,818", 40_500_000_000, "EUR", 1.1),
        ("€53,181,818,182", 58_500_000_000, "EUR", 1.1),
        ("¥360,000,000,000", 2_400_000_000, "JPY", 1 / 150),
        ("¥14,256,000,000,000", 95_040_000_000, "JPY", 1 / 150),
        ("¥75,000,000,000", 500_000_000, "JPY", 1 / 150),
    ],
)
def test_converts_foreign_currencies(raw, expected, currency, rate) -> None:
    result = parse_revenue(raw)

    assert result.status == VALID
    assert result.usd == expected
    assert result.currency == currency
    assert result.fx_rate == pytest.approx(rate)


@pytest.mark.parametrize(
    "raw, expected, low, high, currency",
    [
        ("$90.2M - $99.8M", 95_000_000, 90_200_000, 99_800_000, "USD"),
        ("$1.188B - $1.312B", 1_250_000_000, 1_188_000_000, 1_312_000_000, "USD"),
        ("$10M-$20M", 15_000_000, 10_000_000, 20_000_000, "USD"),
        ("$10M - 20M", 15_000_000, 10_000_000, 20_000_000, "USD"),
        ("1.2B to 1.5B", 1_350_000_000, 1_200_000_000, 1_500_000_000, "USD"),
        ("€10M - 20M", 16_500_000, 11_000_000, 22_000_000, "EUR"),
        ("$0.968B - $1.070B", 1_019_000_000, 968_000_000, 1_070_000_000, "USD"),
    ],
)
def test_parses_ranges_with_midpoint(raw, expected, low, high, currency) -> None:
    result = parse_revenue(raw)

    assert result.status == VALID
    assert result.usd == expected
    assert result.currency == currency
    assert result.is_range is True
    assert result.range_low_usd == low
    assert result.range_high_usd == high


@pytest.mark.parametrize(
    "raw, status",
    [
        (None, MISSING),
        ("", MISSING),
        ("   ", MISSING),
        ("None", MISSING),
        ("null", MISSING),
        ("-", MISSING),
        ("N/A", NOT_AVAILABLE),
        ("n/a", NOT_AVAILABLE),
        ("Not available", NOT_AVAILABLE),
        ("Not disclosed", NOT_DISCLOSED),
        ("not disclosed", NOT_DISCLOSED),
        ("Undisclosed", NOT_DISCLOSED),
    ],
)
def test_missing_and_undisclosed_values_are_not_valid(raw, status) -> None:
    result = parse_revenue(raw)

    assert result.status == status
    assert result.usd is None
    assert result.currency is None
    assert result.fx_rate is None
    assert result.is_range is False


@pytest.mark.parametrize(
    "raw",
    [
        "abc",
        "$",
        "1.2.3B",
        "$0",
        "$0.0",
        "-5M",
        "$10M - ",
        "$10M - €20M",
        "€10M - $20M",
        "1.2B million",
        "100 XYZ",
    ],
)
def test_invalid_values_return_parse_error(raw) -> None:
    result = parse_revenue(raw)

    assert result.status == PARSE_ERROR
    assert result.usd is None
    assert result.currency is None


def test_currency_config_is_loaded() -> None:
    assert {"USD", "EUR", "GBP", "JPY"} <= set(CURRENCIES)
    assert SYMBOLS["$"] == "USD"
    assert SYMBOLS["£"] == "GBP"
    assert SYMBOLS["¥"] == "JPY"


@pytest.mark.skipif(
    not (SAMPLES_DIR / "tech_news.csv").exists(), reason="sample data missing"
)
def test_full_sample_reconciliation() -> None:
    with (SAMPLES_DIR / "tech_news.csv").open(
        "r", encoding="utf-8-sig", newline=""
    ) as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 750
    results = {row["article_id"]: parse_revenue(row["revenue"]) for row in rows}
    counts = Counter(result.status for result in results.values())

    assert counts[VALID] == 558
    assert counts[MISSING] == 66
    assert counts[NOT_AVAILABLE] == 41
    assert counts[NOT_DISCLOSED] == 85
    assert counts[PARSE_ERROR] == 0

    assert results["ART0002"].usd == 310_000_000
    assert results["ART0004"].usd == 980_000_000
    assert results["ART0005"].status == NOT_DISCLOSED
    assert results["ART0007"].usd == 75_000_000_000
    assert results["ART0009"].usd == 1_480_000_000
    assert results["ART0011"].usd == 320_000_000
    assert results["ART0012"].status == NOT_AVAILABLE
    assert results["ART0021"].usd == 2_400_000_000
    assert results["ART0023"].usd == 930_000_000
    assert results["ART0698"].usd == 1_400_000_000
    assert results["ART0750"].usd == 135_000_000
