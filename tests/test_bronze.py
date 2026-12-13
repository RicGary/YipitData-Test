import csv
import hashlib
import shutil
from pathlib import Path

import pytest

from src.build.bronze import EXPECTED_COLUMNS, load_articles
from src.config import Bucket, SAMPLES_DIR
from src.db.connection import connect, initialize_warehouse


def write_batch(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(EXPECTED_COLUMNS)
        writer.writerows(rows)


def test_load_articles_is_idempotent(tmp_path: Path) -> None:
    bucket = Bucket(tmp_path / "bucket").ensure()
    source = bucket.inbox / "batch.csv"
    write_batch(
        source,
        [
            [
                "ART0001",
                "Title A",
                "OpenAI",
                "2023-01-01",
                "AI/ML",
                "$1.2B",
                "Summary A",
                "https://example.com/1",
                "John",
                "1000.0",
            ],
            [
                "ART0002",
                "Title B",
                "Cohere",
                "02/03/2023",
                "Software",
                "N/A",
                "Summary B",
                "https://example.com/2",
                "",
                "1200",
            ],
        ],
    )

    first = load_articles(source, bucket)

    assert first["rows_read"] == 2
    assert first["rows_inserted"] == 2
    assert first["rows_skipped"] == 0
    assert first["file_hash"] == hashlib.sha256(source.read_bytes()).hexdigest()

    second = load_articles(source, bucket)

    assert second["rows_inserted"] == 0
    assert second["rows_skipped"] == 2

    connection = connect(bucket, read_only=True)
    try:
        count = connection.execute(
            "SELECT count(*) FROM bronze.articles_raw"
        ).fetchone()[0]
        row = connection.execute(
            "SELECT article_id, revenue, word_count, source_file, file_hash, "
            "source_row, run_id, pipeline_version "
            "FROM bronze.articles_raw WHERE article_id = 'ART0001'"
        ).fetchone()
    finally:
        connection.close()

    assert count == 2
    assert row[0] == "ART0001"
    assert row[1] == "$1.2B"
    assert row[2] == "1000.0"
    assert row[3] == "batch.csv"
    assert row[4] == first["file_hash"]
    assert row[5] == 1
    assert row[6] == first["run_id"]
    assert row[7] == "0.1.0"

    exported = (bucket.bronze / "articles_raw.csv").read_text(encoding="utf-8")
    assert exported.startswith("article_id,title,company_name")
    assert "ART0001" in exported


def test_rejects_unexpected_columns(tmp_path: Path) -> None:
    bucket = Bucket(tmp_path / "bucket").ensure()
    source = bucket.inbox / "bad.csv"
    source.write_text("article_id,title\nART0001,Title\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unexpected columns"):
        load_articles(source, bucket)


def test_row_without_article_id_rejects_the_file(tmp_path: Path) -> None:
    bucket = initialize_warehouse(Bucket(tmp_path / "bucket").ensure())
    source = bucket.inbox / "batch.csv"
    write_batch(
        source,
        [
            ["ART0001", "Title A", "OpenAI", "2023-01-01", "AI/ML", "$1.0M",
             "Summary", "https://example.com/1", "John", "10"],
            ["   ", "No id", "OpenAI", "2023-01-01", "AI/ML", "$1.0M",
             "Summary", "https://example.com/2", "John", "10"],
        ],
    )

    with pytest.raises(ValueError, match="1 row\\(s\\) without article_id: 2"):
        load_articles(source, bucket)

    connection = connect(bucket, read_only=True)
    try:
        stored = connection.execute(
            "SELECT count(*) FROM bronze.articles_raw"
        ).fetchone()[0]
        loads = connection.execute("SELECT count(*) FROM ops.load").fetchone()[0]
    finally:
        connection.close()
    assert stored == 0
    assert loads == 1


def test_row_with_fewer_fields_rejects_the_file(tmp_path: Path) -> None:
    bucket = initialize_warehouse(Bucket(tmp_path / "bucket").ensure())
    source = bucket.inbox / "short.csv"
    source.write_text(
        ",".join(EXPECTED_COLUMNS)
        + "\nART0001,Title,OpenAI,2023-01-01,AI/ML,$1.0M,Summary,url,John,10\n"
        + "ART0002,Title,OpenAI\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="row 2 has fewer fields"):
        load_articles(source, bucket)

    connection = connect(bucket, read_only=True)
    try:
        stored = connection.execute(
            "SELECT count(*) FROM bronze.articles_raw"
        ).fetchone()[0]
    finally:
        connection.close()
    assert stored == 0


@pytest.mark.skipif(
    not (SAMPLES_DIR / "tech_news.csv").exists(), reason="sample data missing"
)
def test_full_sample_loads_750_rows(tmp_path: Path) -> None:
    bucket = Bucket(tmp_path / "bucket").ensure()
    source = bucket.inbox / "tech_news.csv"
    shutil.copy2(SAMPLES_DIR / "tech_news.csv", source)

    result = load_articles(source, bucket)

    assert result["rows_read"] == 750
    assert result["rows_inserted"] == 750
    assert result["rows_skipped"] == 0

    connection = connect(bucket, read_only=True)
    try:
        count = connection.execute(
            "SELECT count(*) FROM bronze.articles_raw"
        ).fetchone()[0]
        raw_revenue = connection.execute(
            "SELECT revenue FROM bronze.articles_raw WHERE article_id = 'ART0002'"
        ).fetchone()[0]
        undisclosed = connection.execute(
            "SELECT revenue FROM bronze.articles_raw WHERE article_id = 'ART0005'"
        ).fetchone()[0]
    finally:
        connection.close()

    assert count == 750
    assert raw_revenue == "£244,094,488"
    assert undisclosed == "Not disclosed"
