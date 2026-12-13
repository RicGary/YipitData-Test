import csv
from pathlib import Path

import pytest

from src.build.bronze import EXPECTED_COLUMNS, load_articles
from src.build.gold import build_gold
from src.build.silver import build_silver
from src.config import Bucket, SAMPLES_DIR
from src.db.connection import connect

pytestmark = pytest.mark.skipif(
    not (SAMPLES_DIR / "tech_news.csv").exists(), reason="sample data missing"
)


def fetch(bucket, sql, params=None):
    connection = connect(bucket, read_only=True)
    try:
        return connection.execute(sql, params or []).fetchall()
    finally:
        connection.close()


def write_batch(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(EXPECTED_COLUMNS)
        writer.writerows(rows)


@pytest.fixture(scope="module")
def gold_bucket(tmp_path_factory):
    bucket = Bucket(tmp_path_factory.mktemp("gold") / "bucket").ensure()
    load_articles(SAMPLES_DIR / "tech_news.csv", bucket)
    build_silver(bucket, metadata_path=SAMPLES_DIR / "company_metadata.json")
    result = build_gold(
        bucket, metadata_path=SAMPLES_DIR / "company_metadata.json"
    )
    return bucket, result


def test_gold_counts_and_exports(gold_bucket) -> None:
    bucket, result = gold_bucket

    assert result["counts"] == {
        "gold.dim_company": 25,
        "gold.dim_article": 750,
        "gold.fact_arr_observation": 558,
        "ops.unmatched_companies": 5,
    }

    for path in result["exports"].values():
        assert path.is_file(), path

    assert len(result["exports"]) == 4
    assert (bucket.gold / "dim_company.csv").is_file()
    assert (bucket.ops / "unmatched_companies.csv").is_file()
    assert fetch(
        bucket, "SELECT count(*) FROM gold.v_latest_arr_per_company"
    )[0][0] == 25
    assert fetch(
        bucket, "SELECT count(*) FROM gold.v_quarterly_arr"
    )[0][0] == 307


def test_dim_company(gold_bucket) -> None:
    bucket, _ = gold_bucket

    row = fetch(
        bucket,
        "SELECT company_name, is_in_metadata, industry, industry_std, "
        "company_size_category, metadata_issues "
        "FROM gold.dim_company WHERE company_key = 'spacex'",
    )[0]
    assert row == ("SpaceX", True, "AI/ML", "AI_ML", "Large", None)

    row = fetch(
        bucket,
        "SELECT company_name, is_in_metadata, industry, industry_std, "
        "employee_count, company_size_category, metadata_issues "
        "FROM gold.dim_company WHERE company_key = 'cohere'",
    )[0]
    assert row == ("Cohere", False, None, None, None, None, None)

    assert fetch(
        bucket,
        "SELECT metadata_issues, stock_ticker FROM gold.dim_company "
        "WHERE company_key = 'openai'",
    )[0] == ("PRIVATE_WITH_TICKER", "OPEN")
    assert fetch(
        bucket,
        "SELECT metadata_issues FROM gold.dim_company "
        "WHERE company_key = 'meta-ai'",
    )[0][0] == "PUBLIC_WITHOUT_TICKER"
    assert fetch(
        bucket,
        "SELECT count(*) FROM gold.dim_company "
        "WHERE metadata_issues IS NOT NULL",
    )[0][0] == 9

    sizes = dict(
        fetch(
            bucket,
            "SELECT company_key, company_size_category FROM gold.dim_company",
        )
    )
    assert sizes["tesla"] == "Small"
    assert sizes["spacex"] == "Large"


def test_dim_article(gold_bucket) -> None:
    bucket, _ = gold_bucket

    assert fetch(bucket, "SELECT count(*) FROM gold.dim_article")[0][0] == 750

    row = fetch(
        bucket,
        "SELECT company_key, company_age, category, "
        "EXTRACT(YEAR FROM published_date), "
        "EXTRACT(QUARTER FROM published_date), "
        "EXTRACT(MONTH FROM published_date), create_key, update_key "
        "FROM gold.dim_article WHERE article_id = 'ART0001'",
    )[0]
    assert row[0:3] == ("scale-ai", 17, "FINTECH")
    assert row[3:6] == (2020, 1, 2)
    assert row[6] == 1
    assert row[7] == 0
    assert fetch(
        bucket,
        "SELECT published_year, published_quarter, published_month "
        "FROM gold.v_article_dates WHERE article_id = 'ART0001'",
    )[0] == (2020, 1, 2)
    assert fetch(
        bucket,
        "SELECT arr_parse_status FROM ops.article_quality "
        "WHERE article_id = 'ART0001'",
    )[0][0] == "MISSING"

    assert fetch(
        bucket,
        "SELECT company_key, company_age FROM gold.dim_article "
        "WHERE article_id = 'ART0715'",
    )[0] == ("cohere", None)
    assert fetch(
        bucket,
        "SELECT company_key FROM gold.dim_article WHERE article_id = 'ART0734'",
    )[0][0] is None
    assert fetch(
        bucket,
        "SELECT company_match_status FROM ops.article_quality "
        "WHERE article_id = 'ART0734'",
    )[0][0] == "AMBIGUOUS"
    assert fetch(
        bucket,
        "SELECT company_key FROM gold.dim_article WHERE article_id = 'ART0749'",
    )[0][0] == "spacex"
    assert fetch(
        bucket,
        "SELECT company_match_status FROM ops.article_quality "
        "WHERE article_id = 'ART0749'",
    )[0][0] == "ALIAS"


def test_fact_arr_observation(gold_bucket) -> None:
    bucket, _ = gold_bucket

    assert fetch(
        bucket, "SELECT count(*) FROM gold.fact_arr_observation"
    )[0][0] == 558
    assert fetch(
        bucket,
        "SELECT count(*) FROM gold.fact_arr_observation "
        "WHERE company_key IS NULL",
    )[0][0] == 3

    row = fetch(
        bucket,
        "SELECT company_key, as_of_date, arr_usd, is_range "
        "FROM gold.fact_arr_observation WHERE article_id = 'ART0002'",
    )[0]
    assert row[0] == "datarobot"
    assert row[1].isoformat() == "2023-02-23"
    assert row[2:] == (310_000_000, False)

    assert fetch(
        bucket,
        "SELECT count(*) FROM gold.fact_arr_observation "
        "WHERE article_id = 'ART0005'",
    )[0][0] == 0
    assert fetch(
        bucket,
        "SELECT is_range FROM gold.fact_arr_observation "
        "WHERE article_id = 'ART0698'",
    )[0][0] is True


def test_latest_and_quarterly_views(gold_bucket) -> None:
    bucket, _ = gold_bucket

    assert fetch(
        bucket, "SELECT count(*) FROM gold.v_latest_arr_per_company"
    )[0][0] == 25
    assert fetch(
        bucket,
        "SELECT count(*) FROM gold.v_latest_arr_per_company WHERE arr_usd <= 0",
    )[0][0] == 0
    assert fetch(
        bucket,
        "SELECT count(*) FROM (SELECT company_key FROM "
        "gold.v_latest_arr_per_company GROUP BY 1 HAVING count(*) > 1)",
    )[0][0] == 0

    assert fetch(
        bucket, "SELECT count(*) FROM gold.v_quarterly_arr"
    )[0][0] == 307
    assert fetch(
        bucket,
        "SELECT count(*) FROM (SELECT company_key, quarter_start "
        "FROM gold.v_quarterly_arr GROUP BY 1, 2 HAVING count(*) > 1)",
    )[0][0] == 0
    assert fetch(
        bucket,
        "SELECT count(*) FROM gold.v_quarterly_arr "
        "WHERE dayofmonth(quarter_start) <> 1 "
        "OR month(quarter_start) NOT IN (1, 4, 7, 10)",
    )[0][0] == 0


def test_ai_articles_filter(tmp_path: Path) -> None:
    bucket = Bucket(tmp_path / "bucket").ensure()
    batch = bucket.inbox / "batch.csv"
    rows = [
        # (id, category, company, published, revenue)
        ("AI_CATEGORY", "AI/ML", "Anthropic", "2023-01-01", "$100.0M"),
        ("AI_INDUSTRY", "Analytics", "SpaceX", "2023-03-01", "$100.0M"),
        ("AI_BOUNDARY_END", "AI/ML", "Anthropic", "2024-12-31", "$100.0M"),
        ("TOO_OLD", "AI/ML", "Anthropic", "2021-06-01", "$100.0M"),
        ("TOO_NEW", "AI/ML", "Anthropic", "2025-01-01", "$100.0M"),
        ("ARR_NOT_ABOVE_50M", "AI/ML", "Anthropic", "2023-01-01", "$50.0M"),
        ("NOT_AI", "FinTech", "Stripe", "2023-01-01", "$100.0M"),
        ("AI_AMBIGUOUS_COMPANY", "AI/ML", "The Boring Company / SpaceX", "2023-02-01", "$100.0M"),
    ]
    write_batch(
        batch,
        [
            [article_id, f"Title {article_id}", company, published, category,
             revenue, "Summary", f"https://example.com/{article_id}", "John", str(i)]
            for i, (article_id, category, company, published, revenue)
            in enumerate(rows, start=1)
        ],
    )
    load_articles(batch, bucket)
    meta = SAMPLES_DIR / "company_metadata.json"
    build_silver(bucket, metadata_path=meta)
    build_gold(bucket, metadata_path=meta)

    found = fetch(bucket, "SELECT article_id FROM gold.v_ai_articles")
    assert sorted(found) == [
        ("AI_AMBIGUOUS_COMPANY",),
        ("AI_BOUNDARY_END",),
        ("AI_CATEGORY",),
        ("AI_INDUSTRY",),
    ]
    assert fetch(
        bucket,
        "SELECT article_id, company_name, company_key FROM gold.v_arr_observations "
        "WHERE article_id = 'AI_AMBIGUOUS_COMPANY'",
    ) == [("AI_AMBIGUOUS_COMPANY", "The Boring Company / SpaceX", None)]
    assert fetch(
        bucket,
        "SELECT article_id FROM gold.v_arr_observations WHERE industry_std = 'AI_ML'",
    ) == [("AI_INDUSTRY",)]


def test_unmatched_companies(gold_bucket) -> None:
    bucket, _ = gold_bucket

    rows = dict(
        (row[0], (row[1], row[2], row[3]))
        for row in fetch(
            bucket,
            "SELECT company_name_raw, match_status, article_count, article_ids "
            "FROM ops.unmatched_companies",
        )
    )

    assert set(rows) == {
        "Cohere",
        "Hugging Face",
        "Mistral AI",
        "Perplexity AI",
        "The Boring Company / SpaceX",
    }
    assert rows["Cohere"][0:2] == ("NOT_IN_METADATA", 8)
    assert rows["Mistral AI"][0:2] == ("NOT_IN_METADATA", 5)
    assert rows["Perplexity AI"][0:2] == ("NOT_IN_METADATA", 3)
    assert rows["Hugging Face"][0:2] == ("NOT_IN_METADATA", 3)
    assert rows["The Boring Company / SpaceX"][0:2] == ("AMBIGUOUS", 3)
    assert "ART0715" in rows["Cohere"][2]


def test_gold_rebuild_is_idempotent(gold_bucket) -> None:
    bucket, first = gold_bucket

    second = build_gold(
        bucket, metadata_path=SAMPLES_DIR / "company_metadata.json"
    )

    assert second["counts"] == first["counts"]
    assert second["changed"] == 0
    assert fetch(bucket, "SELECT count(*) FROM gold.dim_company")[0][0] == 25
    assert fetch(bucket, "SELECT count(*) FROM gold.dim_article")[0][0] == 750
    assert fetch(
        bucket, "SELECT count(*) FROM gold.fact_arr_observation"
    )[0][0] == 558

    full = build_gold(
        bucket, metadata_path=SAMPLES_DIR / "company_metadata.json", mode="full"
    )
    assert full["counts"] == first["counts"]
    assert full["changed"] == 750


def test_incremental_gold_updates_only_changed(tmp_path: Path) -> None:
    bucket = Bucket(tmp_path / "bucket").ensure()
    load_articles(SAMPLES_DIR / "tech_news.csv", bucket)
    build_silver(bucket, metadata_path=SAMPLES_DIR / "company_metadata.json")

    first = build_gold(
        bucket, metadata_path=SAMPLES_DIR / "company_metadata.json"
    )
    assert first["changed"] == 750

    batch = bucket.inbox / "batch2.csv"
    write_batch(
        batch,
        [
            [
                "ART0751",
                "SpaceX new ARR",
                "SpaceX",
                "2025-06-30",
                "AI/ML",
                "$200.0M",
                "Summary",
                "https://example.com/751",
                "John",
                "100",
            ]
        ],
    )
    load_articles(batch, bucket)

    silver = build_silver(
        bucket, metadata_path=SAMPLES_DIR / "company_metadata.json"
    )
    assert silver["changed"] == 1
    assert silver["rows"] == 751

    gold = build_gold(
        bucket, metadata_path=SAMPLES_DIR / "company_metadata.json"
    )
    assert gold["changed"] == 1
    assert gold["counts"]["gold.dim_article"] == 751
    assert gold["counts"]["gold.fact_arr_observation"] == 559

    row = fetch(
        bucket,
        "SELECT as_of_date, arr_usd FROM gold.v_latest_arr_per_company "
        "WHERE company_key = 'spacex'",
    )[0]
    assert row[0].isoformat() == "2025-06-30"
    assert row[1] == 200_000_000
    assert fetch(
        bucket, "SELECT count(*) FROM gold.v_quarterly_arr"
    )[0][0] == 308

    again = build_gold(
        bucket, metadata_path=SAMPLES_DIR / "company_metadata.json"
    )
    assert again["changed"] == 0
    assert again["counts"] == gold["counts"]
