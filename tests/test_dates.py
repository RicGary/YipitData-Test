import csv
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from src.config import SAMPLES_DIR
from src.parsing.dates import INVALID, MISSING, VALID, parse_date


@pytest.mark.parametrize(
    "raw, expected, fmt, ambiguous",
    [
        ("2023-02-07", date(2023, 2, 7), "ISO", False),
        ("2020-09-27T00:00:00Z", date(2020, 9, 27), "ISO_TIMESTAMP", False),
        ("2024-02-29", date(2024, 2, 29), "ISO", False),
        ("21 Feb 2020", date(2020, 2, 21), "D_MON_Y", False),
        ("27 Sep 2020", date(2020, 9, 27), "D_MON_Y", False),
        ("05 Sep 2023", date(2023, 9, 5), "D_MON_Y", False),
        ("29 Feb 2024", date(2024, 2, 29), "D_MON_Y", False),
        ("August 15, 2023", date(2023, 8, 15), "MONTH_D_Y", False),
        ("October 19, 2022", date(2022, 10, 19), "MONTH_D_Y", False),
        ("December 02, 2024", date(2024, 12, 2), "MONTH_D_Y", False),
        ("August 15 2023", date(2023, 8, 15), "MONTH_D_Y", False),
        ("23-08-2023", date(2023, 8, 23), "NUMERIC_DASH", False),
        ("01-23-2023", date(2023, 1, 23), "NUMERIC_DASH", False),
        ("11-13-2024", date(2024, 11, 13), "NUMERIC_DASH", False),
        ("04-05-2021", date(2021, 5, 4), "NUMERIC_DASH", True),
        ("12/28/2021", date(2021, 12, 28), "NUMERIC_SLASH", False),
        ("13/05/2021", date(2021, 5, 13), "NUMERIC_SLASH", False),
        ("02/23/2023", date(2023, 2, 23), "NUMERIC_SLASH", False),
        ("02/09/2023", date(2023, 2, 9), "NUMERIC_SLASH", True),
    ],
)
def test_parses_date_families(raw, expected, fmt, ambiguous) -> None:
    result = parse_date(raw)

    assert result.status == VALID
    assert result.date == expected
    assert result.year == expected.year
    assert result.month == expected.month
    assert result.quarter == (expected.month - 1) // 3 + 1
    assert result.format == fmt
    assert result.ambiguous is ambiguous


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_missing_dates(raw) -> None:
    result = parse_date(raw)

    assert result.status == MISSING
    assert result.date is None
    assert result.year is None
    assert result.quarter is None
    assert result.month is None
    assert result.ambiguous is False
    assert result.format is None


@pytest.mark.parametrize(
    "raw",
    [
        "2023-13-01",
        "2023-02-30",
        "31 Feb 2023",
        "29 Feb 2023",
        "02/30/2023",
        "13-13-2023",
        "not a date",
        "2023/01/15",
        "32 Jan 2020",
        "Jan 32, 2020",
        "2023-2-7",
    ],
)
def test_invalid_dates(raw) -> None:
    result = parse_date(raw)

    assert result.status == INVALID
    assert result.date is None
    assert result.year is None
    assert result.quarter is None
    assert result.month is None
    assert result.ambiguous is False
    assert result.format is None


@pytest.mark.skipif(
    not (SAMPLES_DIR / "tech_news.csv").exists(), reason="sample data missing"
)
def test_full_sample_dates() -> None:
    with (SAMPLES_DIR / "tech_news.csv").open(
        "r", encoding="utf-8-sig", newline=""
    ) as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 750
    results = {
        row["article_id"]: parse_date(row["published_date"]) for row in rows
    }
    counts = Counter(result.status for result in results.values())

    assert counts[VALID] == 750
    assert counts[INVALID] == 0
    assert counts[MISSING] == 0
    assert sum(result.ambiguous for result in results.values()) == 106

    formats = Counter(result.format for result in results.values())
    assert formats == {
        "ISO": 109,
        "ISO_TIMESTAMP": 123,
        "D_MON_Y": 141,
        "MONTH_D_Y": 120,
        "NUMERIC_DASH": 146,
        "NUMERIC_SLASH": 111,
    }

    assert results["ART0001"].date == date(2020, 2, 21)
    assert results["ART0005"].date == date(2021, 12, 28)
    assert results["ART0011"].date == date(2021, 10, 25)
    assert results["ART0013"].date == date(2023, 8, 23)
    assert results["ART0023"].date == date(2021, 9, 11)
    assert results["ART0713"].date == date(2023, 1, 23)
    assert results["ART0748"].date == date(2024, 11, 13)
