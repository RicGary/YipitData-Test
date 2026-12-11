from pathlib import Path

from src.config import Bucket, bucket_paths


def test_bucket_builds_layer_paths(tmp_path: Path) -> None:
    bucket = Bucket(tmp_path / "bucket")

    assert bucket.root == (tmp_path / "bucket").resolve()
    assert bucket.bronze == bucket.root / "bronze"
    assert bucket.silver == bucket.root / "silver"
    assert bucket.gold == bucket.root / "gold"
    assert bucket.inbox == bucket.root / "landing" / "inbox"
    assert bucket.duckdb_path == bucket.root / "warehouse" / "tech_news.duckdb"


def test_ensure_creates_every_directory(tmp_path: Path) -> None:
    bucket = Bucket(tmp_path / "bucket").ensure()

    for directory in bucket.directories():
        assert directory.is_dir(), directory


def test_bucket_root_respects_environment(monkeypatch, tmp_path: Path) -> None:
    custom = tmp_path / "custom-bucket"
    monkeypatch.setenv("YIPIT_BUCKET", str(custom))

    assert bucket_paths().root == custom.resolve()
