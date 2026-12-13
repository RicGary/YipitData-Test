import csv
import re
import shutil
from pathlib import Path

import pytest

from src.build.bronze import EXPECTED_COLUMNS
from src.cli import main
from src.config import Bucket, SAMPLES_DIR
from src.db.connection import connect


def test_init_command_creates_bucket(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setenv("YIPIT_BUCKET", str(tmp_path / "bucket"))

    assert main(["init"]) == 0

    assert (tmp_path / "bucket" / "warehouse" / "tech_news.duckdb").is_file()
    assert "Schemas:" in capsys.readouterr().out


@pytest.mark.skipif(
    not (SAMPLES_DIR / "tech_news.csv").exists(), reason="sample data missing"
)
def test_seed_command_copies_samples(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("YIPIT_BUCKET", str(tmp_path / "bucket"))

    assert main(["seed"]) == 0

    assert (tmp_path / "bucket" / "landing" / "inbox" / "tech_news.csv").is_file()
    assert (tmp_path / "bucket" / "reference" / "company_metadata.json").is_file()


@pytest.mark.skipif(
    not (SAMPLES_DIR / "tech_news.csv").exists(), reason="sample data missing"
)
def test_run_command_ingests_sample(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("YIPIT_BUCKET", str(tmp_path / "bucket"))

    assert main(["seed"]) == 0
    assert main(["run"]) == 0
    assert main(["silver"]) == 0

    bucket = Bucket(tmp_path / "bucket")
    assert not any(bucket.inbox.glob("*.csv"))
    assert not any(bucket.processing.glob("*.csv"))
    assert len(list(bucket.archive.glob("*/*.csv"))) == 1

    connection = connect(bucket, read_only=True)
    try:
        count = connection.execute(
            "SELECT count(*) FROM bronze.articles_raw"
        ).fetchone()[0]
        gold_count = connection.execute(
            "SELECT count(*) FROM gold.fact_arr_observation"
        ).fetchone()[0]
    finally:
        connection.close()

    assert count == 750
    assert gold_count == 558


def test_archive_folder_is_named_by_run_time(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("YIPIT_BUCKET", str(tmp_path / "bucket"))

    bucket = Bucket(tmp_path / "bucket").ensure()
    shutil.copy2(
        SAMPLES_DIR / "company_metadata.json",
        bucket.reference / "company_metadata.json",
    )
    good = bucket.inbox / "01_good.csv"
    with good.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(EXPECTED_COLUMNS)
        writer.writerow(
            ["ART9001", "Good", "OpenAI", "2024-01-01", "AI/ML", "$100.0M",
             "Summary", "https://example.com/9001", "John", "100"]
        )

    assert main(["run"]) == 0

    folders = [path.name for path in bucket.archive.iterdir() if path.is_dir()]
    assert len(folders) == 1
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}", folders[0])
    assert (bucket.archive / folders[0] / "01_good.csv").is_file()


def test_run_quarantines_bad_file(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("YIPIT_BUCKET", str(tmp_path / "bucket"))

    bucket = Bucket(tmp_path / "bucket").ensure()
    shutil.copy2(
        SAMPLES_DIR / "company_metadata.json",
        bucket.reference / "company_metadata.json",
    )

    good = bucket.inbox / "01_good.csv"
    with good.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(EXPECTED_COLUMNS)
        writer.writerow(
            [
                "ART9001",
                "Good article",
                "OpenAI",
                "2024-01-01",
                "AI/ML",
                "$100.0M",
                "Summary",
                "https://example.com/9001",
                "John",
                "100",
            ]
        )

    bad = bucket.inbox / "02_bad.csv"
    with bad.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["article_id", "title"])
        writer.writerow(["ART9002", "Missing columns"])

    assert main(["run"]) == 0

    assert not bad.exists()
    assert (bucket.failed / "02_bad.csv").is_file()
    assert (bucket.failed / "02_bad.csv.error.txt").is_file()
    assert not any(bucket.inbox.glob("*.csv"))
    assert not any(bucket.processing.glob("*.csv"))
    assert len(list(bucket.archive.glob("*/*.csv"))) == 1

    connection = connect(bucket, read_only=True)
    try:
        silver_count = connection.execute(
            "SELECT count(*) FROM silver.articles"
        ).fetchone()[0]
        load_count = connection.execute(
            "SELECT count(*) FROM ops.load WHERE load_key > 0"
        ).fetchone()[0]
    finally:
        connection.close()

    assert silver_count == 1
    assert load_count == 1
