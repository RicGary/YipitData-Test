import csv
import json
import shutil
from pathlib import Path

import pytest

from src.build.bronze import EXPECTED_COLUMNS, load_articles
from src.build.gold import build_gold
from src.build.silver import build_silver
from src.config import Bucket, SAMPLES_DIR
from src.db.connection import connect


def write_batch(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(EXPECTED_COLUMNS)
        writer.writerows(rows)


def article(article_id, company, published, revenue, row_id):
    return [
        article_id,
        f"Title {article_id}",
        company,
        published,
        "AI/ML",
        revenue,
        "Summary",
        f"https://example.com/{article_id}",
        "John",
        str(row_id),
    ]


def copy_metadata(tmp_path):
    meta = tmp_path / "company_metadata.json"
    shutil.copy(SAMPLES_DIR / "company_metadata.json", meta)
    return meta


def add_company(meta, name, founded_year=2019):
    data = json.loads(meta.read_text(encoding="utf-8"))
    data[name] = {
        "founded_year": founded_year,
        "headquarters": "Toronto",
        "employee_count": 500,
        "industry": "AI/ML",
        "is_public": False,
        "stock_ticker": None,
    }
    meta.write_text(json.dumps(data), encoding="utf-8")


def fetch(bucket, sql):
    connection = connect(bucket, read_only=True)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


@pytest.fixture
def bucket_with_batch(tmp_path):
    bucket = Bucket(tmp_path / "bucket").ensure()
    batch = bucket.inbox / "batch.csv"
    write_batch(
        batch,
        [
            article("ART1", "OpenAI", "2023-01-01", "$100.0M", 1),
            article("ART2", "Cohere", "2023-05-01", "$50.0M", 2),
        ],
    )
    load_articles(batch, bucket)
    return bucket


def test_metadata_change_rebuilds_silver_and_gold(bucket_with_batch, tmp_path) -> None:
    bucket = bucket_with_batch
    meta = copy_metadata(tmp_path)

    build_silver(bucket, metadata_path=meta)
    build_gold(bucket, metadata_path=meta)
    assert fetch(
        bucket,
        "SELECT company_match_status FROM ops.article_quality "
        "WHERE article_id = 'ART2'",
    ) == [("NOT_IN_METADATA",)]

    add_company(meta, "Cohere")
    add_company(meta, "OpenAI", founded_year=2000)

    silver = build_silver(bucket, metadata_path=meta)
    assert silver["mode"] == "full"
    assert silver["changed"] == 2

    gold = build_gold(bucket, metadata_path=meta)
    assert gold["mode"] == "full"
    assert fetch(
        bucket,
        "SELECT is_in_metadata FROM gold.dim_company WHERE company_key = 'cohere'",
    ) == [(True,)]
    assert fetch(
        bucket,
        "SELECT company_age FROM gold.dim_article WHERE article_id = 'ART1'",
    ) == [(23,)]

    again = build_silver(bucket, metadata_path=meta)
    assert again["mode"] == "incremental"
    assert again["changed"] == 0


def test_gold_refuses_stale_silver(bucket_with_batch, tmp_path) -> None:
    bucket = bucket_with_batch
    meta = copy_metadata(tmp_path)
    build_silver(bucket, metadata_path=meta)

    add_company(meta, "Cohere")

    with pytest.raises(ValueError, match="run `python main.py silver` before gold"):
        build_gold(bucket, metadata_path=meta)


def test_invalid_date_arr_is_kept_out_of_fact(tmp_path) -> None:
    bucket = Bucket(tmp_path / "bucket").ensure()
    batch = bucket.inbox / "batch.csv"
    write_batch(
        batch,
        [
            article("ART1", "OpenAI", "not-a-date", "$100.0M", 1),
            article("ART2", "SpaceX", "2023-05-01", "$100.0M", 2),
        ],
    )
    load_articles(batch, bucket)
    meta = SAMPLES_DIR / "company_metadata.json"

    build_silver(bucket, metadata_path=meta)
    result = build_gold(bucket, metadata_path=meta)

    assert result["counts"]["gold.fact_arr_observation"] == 1
    assert fetch(
        bucket,
        "SELECT article_id FROM gold.fact_arr_observation",
    ) == [("ART2",)]
    assert fetch(
        bucket,
        "SELECT arr_parse_status, date_parse_status FROM ops.article_quality "
        "WHERE article_id = 'ART1'",
    ) == [("VALID", "INVALID")]
    assert fetch(
        bucket,
        "SELECT count(*) FROM gold.v_quarterly_arr WHERE quarter_start IS NULL",
    ) == [(0,)]


def test_default_metadata_comes_from_the_given_bucket(tmp_path) -> None:
    bucket = Bucket(tmp_path / "bucket").ensure()
    shutil.copy(
        SAMPLES_DIR / "company_metadata.json",
        bucket.reference / "company_metadata.json",
    )
    add_company(bucket.reference / "company_metadata.json", "Cohere")

    batch = bucket.inbox / "batch.csv"
    write_batch(batch, [article("ART1", "Cohere", "2023-05-01", "$50.0M", 1)])
    load_articles(batch, bucket)

    build_silver(bucket)
    rows = fetch(
        bucket,
        "SELECT q.company_match_status FROM ops.article_quality q "
        "WHERE q.article_id = 'ART1'",
    )
    assert rows == [("EXACT",)]
