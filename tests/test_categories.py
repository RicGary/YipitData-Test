import csv
from collections import Counter
from pathlib import Path

import pytest

from src.config import SAMPLES_DIR
from src.parsing.categories import CATEGORIES, parse_category
from src.parsing.parsing_config import MISSING, UNKNOWN, VALID


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Artificial Intelligence", "AI_ML"),
        ("AI/ML", "AI_ML"),
        ("AI & ML", "AI_ML"),
        ("Machine Learning", "AI_ML"),
        ("Big Data", "DATA_ANALYTICS"),
        ("Analytics", "DATA_ANALYTICS"),
        ("Data Analytics", "DATA_ANALYTICS"),
        ("Financial Technology", "FINTECH"),
        ("FinTech", "FINTECH"),
        ("Finance", "FINTECH"),
        ("Cloud Computing", "CLOUD"),
        ("Cloud", "CLOUD"),
        ("Cloud Services", "CLOUD"),
        ("Cybersecurity", "CYBERSECURITY"),
        ("InfoSec", "CYBERSECURITY"),
        ("Security", "CYBERSECURITY"),
        ("Software", "SOFTWARE"),
        ("Enterprise Software", "SOFTWARE"),
        ("SaaS", "SAAS"),
    ],
)
def test_maps_all_source_categories(raw, expected) -> None:
    result = parse_category(raw)

    assert result.status == VALID
    assert result.category == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("ai/ml", "AI_ML"),
        ("  machine learning  ", "AI_ML"),
        ("FINTECH", "FINTECH"),
        ("cloud services", "CLOUD"),
        ("  Data   Analytics ", "DATA_ANALYTICS"),
    ],
)
def test_normalizes_case_and_whitespace(raw, expected) -> None:
    result = parse_category(raw)

    assert result.status == VALID
    assert result.category == expected


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_missing_categories(raw) -> None:
    result = parse_category(raw)

    assert result.status == MISSING
    assert result.category is None


@pytest.mark.parametrize(
    "raw", ["Quantum Computing", "Blockchain", "Unknown"]
)
def test_unknown_categories_are_flagged(raw) -> None:
    result = parse_category(raw)

    assert result.status == UNKNOWN
    assert result.category is None


def test_taxonomy_has_seven_canonical_values() -> None:
    assert set(CATEGORIES) == {
        "AI_ML",
        "DATA_ANALYTICS",
        "FINTECH",
        "CLOUD",
        "CYBERSECURITY",
        "SOFTWARE",
        "SAAS",
    }


@pytest.mark.skipif(
    not (SAMPLES_DIR / "tech_news.csv").exists(), reason="sample data missing"
)
def test_full_sample_categories() -> None:
    with (SAMPLES_DIR / "tech_news.csv").open(
        "r", encoding="utf-8-sig", newline=""
    ) as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 750
    results = {
        row["article_id"]: parse_category(row["category"]) for row in rows
    }

    assert all(result.status == VALID for result in results.values())
    counts = Counter(result.category for result in results.values())
    assert counts == {
        "AI_ML": 161,
        "DATA_ANALYTICS": 131,
        "FINTECH": 124,
        "CLOUD": 119,
        "CYBERSECURITY": 104,
        "SOFTWARE": 77,
        "SAAS": 34,
    }

    assert results["ART0001"].category == "FINTECH"
    assert results["ART0002"].category == "SOFTWARE"
    assert results["ART0003"].category == "DATA_ANALYTICS"
    assert results["ART0011"].category == "AI_ML"
    assert results["ART0012"].category == "CLOUD"
    assert results["ART0013"].category == "CYBERSECURITY"
    assert results["ART0023"].category == "SAAS"
