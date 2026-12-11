import csv
from collections import Counter
from pathlib import Path

import pytest

from src.config import SAMPLES_DIR
from src.resolution.company_matcher import (
    ALIAS,
    AMBIGUOUS,
    EXACT,
    FUZZY,
    MISSING,
    NOT_IN_METADATA,
    PRIVATE_WITH_TICKER,
    PUBLIC_WITHOUT_TICKER,
    load_company_metadata,
    load_resolver,
)

pytestmark = pytest.mark.skipif(
    not (SAMPLES_DIR / "company_metadata.json").exists(),
    reason="sample metadata missing",
)


@pytest.fixture(scope="module")
def resolver():
    return load_resolver(SAMPLES_DIR / "company_metadata.json")


@pytest.mark.parametrize(
    "name", ["OpenAI", "NVIDIA", "Amazon Web Services", "Scale AI"]
)
def test_exact_match(resolver, name) -> None:
    result = resolver.resolve(name)

    assert result.status == EXACT
    assert result.company_name == name
    assert result.match_score == 1.0
    assert result.is_in_metadata is True


@pytest.mark.parametrize(
    "raw, canonical",
    [
        ("AWS", "Amazon Web Services"),
        ("Amazon Web Services (AWS)", "Amazon Web Services"),
        ("Azure", "Microsoft"),
        ("Microsoft Azure", "Microsoft"),
        ("DeepMind", "Google DeepMind"),
        ("Google Deepmind", "Google DeepMind"),
        ("Meta AI Research", "Meta AI"),
        ("Facebook AI Research", "Meta AI"),
        ("Nvidia", "NVIDIA"),
        ("NVIDIA Corporation", "NVIDIA"),
        ("Open AI", "OpenAI"),
        ("OpenAI Inc.", "OpenAI"),
        ("Databricks Inc.", "Databricks"),
        ("Snowflake Inc.", "Snowflake"),
        ("CloudFlare", "Cloudflare"),
        ("Data Robot", "DataRobot"),
        ("Mongo DB", "MongoDB"),
        ("Palantir Technologies", "Palantir"),
        ("Stripe Inc.", "Stripe"),
        ("xAI", "SpaceX"),
        ("SpaceXSI", "SpaceX"),
    ],
)
def test_alias_match(resolver, raw, canonical) -> None:
    result = resolver.resolve(raw)

    assert result.status == ALIAS
    assert result.company_name == canonical
    assert result.match_score == 1.0
    assert result.is_in_metadata is True


@pytest.mark.parametrize(
    "raw, canonical",
    [
        ("microsoft", "Microsoft"),
        ("tesla", "Tesla"),
        ("scale ai", "Scale AI"),
    ],
)
def test_normalized_exact_match(resolver, raw, canonical) -> None:
    result = resolver.resolve(raw)

    assert result.status == EXACT
    assert result.company_name == canonical


def test_ambiguous_name_is_not_linked(resolver) -> None:
    result = resolver.resolve("The Boring Company / SpaceX")

    assert result.status == AMBIGUOUS
    assert result.company_name is None
    assert result.match_score is None
    assert result.is_in_metadata is False


@pytest.mark.parametrize(
    "name", ["Cohere", "Mistral AI", "Perplexity AI", "Hugging Face"]
)
def test_unmatched_companies(resolver, name) -> None:
    result = resolver.resolve(name)

    assert result.status == NOT_IN_METADATA
    assert result.company_name is None
    assert result.is_in_metadata is False


@pytest.mark.parametrize(
    "raw, canonical",
    [("Microsft", "Microsoft"), ("Databriks", "Databricks")],
)
def test_fuzzy_match(resolver, raw, canonical) -> None:
    result = resolver.resolve(raw)

    assert result.status == FUZZY
    assert result.company_name == canonical
    assert result.match_score >= 0.92
    assert result.is_in_metadata is True


def test_low_fuzzy_score_is_not_auto_linked(resolver) -> None:
    result = resolver.resolve("Anthropik")

    assert result.status == NOT_IN_METADATA
    assert result.company_name is None


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_missing_company_names(resolver, raw) -> None:
    result = resolver.resolve(raw)

    assert result.status == MISSING
    assert result.company_name is None
    assert result.match_score is None


def test_metadata_issues_are_flagged_without_rewriting() -> None:
    metadata = load_company_metadata(SAMPLES_DIR / "company_metadata.json")

    assert len(metadata) == 21
    assert metadata["OpenAI"].issues == (PRIVATE_WITH_TICKER,)
    assert metadata["Meta AI"].issues == (PUBLIC_WITHOUT_TICKER,)
    assert sum(bool(company.issues) for company in metadata.values()) == 9
    assert metadata["OpenAI"].stock_ticker == "OPEN"


def test_full_sample_resolution(resolver) -> None:
    with (SAMPLES_DIR / "tech_news.csv").open(
        "r", encoding="utf-8-sig", newline=""
    ) as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 750
    assert len({row["company_name"] for row in rows}) == 46

    results = {
        row["article_id"]: resolver.resolve(row["company_name"]) for row in rows
    }
    counts = Counter(result.status for result in results.values())

    assert counts[EXACT] == 665
    assert counts[ALIAS] == 63
    assert counts[AMBIGUOUS] == 3
    assert counts[NOT_IN_METADATA] == 19
    assert counts[FUZZY] == 0
    assert counts[MISSING] == 0

    assert results["ART0001"].company_name == "Scale AI"
    assert results["ART0700"].company_name == "NVIDIA"
    assert results["ART0701"].company_name == "Anthropic"
    assert results["ART0715"].status == NOT_IN_METADATA
    assert results["ART0734"].status == AMBIGUOUS
    assert results["ART0749"].company_name == "SpaceX"
    assert results["ART0749"].status == ALIAS
