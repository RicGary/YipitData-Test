import csv
from pathlib import Path

import pytest

from src.build.bronze import EXPECTED_COLUMNS, load_articles
from src.build.silver import build_silver
from src.config import Bucket, SAMPLES_DIR
from src.db.connection import connect


def write_batch(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(EXPECTED_COLUMNS)
        writer.writerows(rows)


def test_build_silver_types_and_flags(tmp_path: Path) -> None:
    bucket = Bucket(tmp_path / "bucket").ensure()
    source = bucket.inbox / "batch.csv"
    write_batch(
        source,
        [
            [
                "ART0001",
                "Title A",
                "AWS",
                "23-08-2023",
                "AI/ML",
                "£244,094,488",
                "Summary A",
                "https://example.com/1",
                "John",
                "1000.0",
            ],
            [
                "ART0002",
                "Title B",
                "The Boring Company / SpaceX",
                "02/09/2023",
                "Quantum Computing",
                "N/A",
                "Summary B",
                "https://example.com/2",
                "",
                "",
            ],
            [
                "ART0003",
                "Title C",
                "Cohere",
                "2023-02-30",
                "SaaS",
                "$1.2B - $1.5B",
                "Summary C",
                "https://example.com/3",
                "Jane",
                "1200",
            ],
            [
                "ART0004",
                "Title D",
                "NVIDIA Corporation",
                "2020-09-27T00:00:00Z",
                "Finance",
                "75000.0M USD",
                "Summary D",
                "https://example.com/4",
                "Sam",
                "",
            ],
        ],
    )
    load_articles(source, bucket)

    result = build_silver(
        bucket, metadata_path=SAMPLES_DIR / "company_metadata.json"
    )

    assert result["rows"] == 4
    assert result["arr_valid"] == 3

    connection = connect(bucket, read_only=True)
    try:
        first = connection.execute(
            "SELECT company_name, company_match_status, company_is_in_metadata, "
            "published_date, published_year, published_quarter, published_month, "
            "date_parse_status, date_was_ambiguous, date_format, category, "
            "category_parse_status, arr_parse_status, arr_usd, currency, fx_rate, "
            "is_range, range_low_usd, range_high_usd, word_count "
            "FROM silver.articles WHERE article_id = 'ART0001'"
        ).fetchone()
        second = connection.execute(
            "SELECT company_name, company_match_status, company_is_in_metadata, "
            "published_date, date_was_ambiguous, category, category_parse_status, "
            "arr_parse_status, arr_usd, word_count "
            "FROM silver.articles WHERE article_id = 'ART0002'"
        ).fetchone()
        third = connection.execute(
            "SELECT company_name, company_match_status, published_date, "
            "date_parse_status, date_was_ambiguous, category, arr_parse_status, "
            "arr_usd, is_range, range_low_usd, range_high_usd, word_count "
            "FROM silver.articles WHERE article_id = 'ART0003'"
        ).fetchone()
        fourth = connection.execute(
            "SELECT company_name, company_match_status, published_date, "
            "date_format, arr_usd "
            "FROM silver.articles WHERE article_id = 'ART0004'"
        ).fetchone()
        count = connection.execute(
            "SELECT count(*) FROM silver.articles"
        ).fetchone()[0]
    finally:
        connection.close()

    assert first[0:3] == ("Amazon Web Services", "ALIAS", True)
    assert first[3].isoformat() == "2023-08-23"
    assert first[4:7] == (2023, 3, 8)
    assert first[7:10] == ("VALID", False, "NUMERIC_DASH")
    assert first[10:19] == (
        "AI_ML",
        "VALID",
        "VALID",
        310_000_000,
        "GBP",
        1.27,
        False,
        None,
        None,
    )
    assert first[19] == 1000

    assert second[0:3] == (None, "AMBIGUOUS", False)
    assert second[3].isoformat() == "2023-02-09"
    assert second[4:6] == (True, None)
    assert second[6:9] == ("UNKNOWN", "NOT_AVAILABLE", None)
    assert second[9] is None

    assert third[0:2] == (None, "NOT_IN_METADATA")
    assert third[2] is None
    assert third[3:6] == ("INVALID", False, "SAAS")
    assert third[6:12] == (
        "VALID",
        1_350_000_000,
        True,
        1_200_000_000,
        1_500_000_000,
        1200,
    )

    assert fourth[0:2] == ("NVIDIA", "ALIAS")
    assert fourth[2].isoformat() == "2020-09-27"
    assert fourth[3:5] == ("ISO_TIMESTAMP", 75_000_000_000)

    assert count == 4
    assert (bucket.silver / "articles.csv").is_file()

    second_build = build_silver(
        bucket, metadata_path=SAMPLES_DIR / "company_metadata.json"
    )
    assert second_build["rows"] == 4

    connection = connect(bucket, read_only=True)
    try:
        count = connection.execute(
            "SELECT count(*) FROM silver.articles"
        ).fetchone()[0]
    finally:
        connection.close()
    assert count == 4


@pytest.mark.skipif(
    not (SAMPLES_DIR / "tech_news.csv").exists(), reason="sample data missing"
)
def test_full_sample_silver(tmp_path: Path) -> None:
    bucket = Bucket(tmp_path / "bucket").ensure()
    load_articles(SAMPLES_DIR / "tech_news.csv", bucket)

    result = build_silver(
        bucket, metadata_path=SAMPLES_DIR / "company_metadata.json"
    )
    assert result["rows"] == 750
    assert result["arr_valid"] == 558

    connection = connect(bucket, read_only=True)
    try:
        assert connection.execute(
            "SELECT count(*) FROM silver.articles"
        ).fetchone()[0] == 750

        arr_counts = dict(
            connection.execute(
                "SELECT arr_parse_status, count(*) FROM silver.articles "
                "GROUP BY 1"
            ).fetchall()
        )
        assert arr_counts == {
            "VALID": 558,
            "MISSING": 66,
            "NOT_AVAILABLE": 41,
            "NOT_DISCLOSED": 85,
        }

        date_counts = dict(
            connection.execute(
                "SELECT date_parse_status, count(*) FROM silver.articles "
                "GROUP BY 1"
            ).fetchall()
        )
        assert date_counts == {"VALID": 750}

        category_counts = dict(
            connection.execute(
                "SELECT category_parse_status, count(*) FROM silver.articles "
                "GROUP BY 1"
            ).fetchall()
        )
        assert category_counts == {"VALID": 750}

        company_counts = dict(
            connection.execute(
                "SELECT company_match_status, count(*) FROM silver.articles "
                "GROUP BY 1"
            ).fetchall()
        )
        assert company_counts == {
            "EXACT": 665,
            "ALIAS": 63,
            "AMBIGUOUS": 3,
            "NOT_IN_METADATA": 19,
        }

        assert connection.execute(
            "SELECT count(*) FROM silver.articles WHERE date_was_ambiguous"
        ).fetchone()[0] == 106

        assert connection.execute(
            "SELECT arr_usd FROM silver.articles WHERE article_id = 'ART0002'"
        ).fetchone()[0] == 310_000_000
        assert connection.execute(
            "SELECT arr_parse_status FROM silver.articles "
            "WHERE article_id = 'ART0005'"
        ).fetchone()[0] == "NOT_DISCLOSED"
        assert connection.execute(
            "SELECT arr_usd FROM silver.articles WHERE article_id = 'ART0007'"
        ).fetchone()[0] == 75_000_000_000
        assert connection.execute(
            "SELECT arr_usd FROM silver.articles WHERE article_id = 'ART0021'"
        ).fetchone()[0] == 2_400_000_000
        assert connection.execute(
            "SELECT is_range FROM silver.articles WHERE article_id = 'ART0698'"
        ).fetchone()[0] is True
        assert connection.execute(
            "SELECT company_name FROM silver.articles WHERE article_id = 'ART0001'"
        ).fetchone()[0] == "Scale AI"
        assert connection.execute(
            "SELECT company_name FROM silver.articles WHERE article_id = 'ART0700'"
        ).fetchone()[0] == "NVIDIA"
        assert connection.execute(
            "SELECT company_name FROM silver.articles WHERE article_id = 'ART0749'"
        ).fetchone()[0] == "SpaceX"
        assert connection.execute(
            "SELECT company_name FROM silver.articles "
            "WHERE article_id = 'ART0715'"
        ).fetchone()[0] is None
        assert connection.execute(
            "SELECT word_count FROM silver.articles WHERE article_id = 'ART0011'"
        ).fetchone()[0] is None
    finally:
        connection.close()

    assert (bucket.silver / "articles.csv").is_file()
