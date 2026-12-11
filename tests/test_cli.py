from pathlib import Path

import pytest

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

    connection = connect(Bucket(tmp_path / "bucket"), read_only=True)
    try:
        count = connection.execute(
            "SELECT count(*) FROM bronze.articles_raw"
        ).fetchone()[0]
    finally:
        connection.close()

    assert count == 750
