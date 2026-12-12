"""Paths and configuration shared by the pipeline.

The data lake lives outside the repository so that generated artifacts do not
pollute the source tree. Its root is controlled by the ``YIPIT_BUCKET``
environment variable and defaults to ``D:\\Temp\\YipitDataBucket``.
"""

import os
from pathlib import Path

import yaml

BUCKET_ENV_VAR = "YIPIT_BUCKET"
DEFAULT_BUCKET_ROOT = r"D:\Temp\YipitDataBucket"

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = PROJECT_ROOT / "config"
SAMPLES_DIR = PROJECT_ROOT / "Samples"


class Bucket:
    """Resolved locations inside the data bucket."""

    def __init__(self, root=None):
        raw_root = root or os.environ.get(BUCKET_ENV_VAR, DEFAULT_BUCKET_ROOT)
        self.root = Path(raw_root).expanduser().resolve()
        self.landing = self.root / "landing"
        self.inbox = self.landing / "inbox"
        self.processing = self.landing / "processing"
        self.archive = self.landing / "archive"
        self.failed = self.landing / "failed"
        self.reference = self.root / "reference"
        self.bronze = self.root / "bronze"
        self.silver = self.root / "silver"
        self.gold = self.root / "gold"
        self.ops = self.root / "ops"
        self.warehouse = self.root / "warehouse"
        self.duckdb_path = self.warehouse / "tech_news.duckdb"

    def directories(self):
        return (
            self.root,
            self.landing,
            self.inbox,
            self.processing,
            self.archive,
            self.failed,
            self.reference,
            self.bronze,
            self.silver,
            self.gold,
            self.ops,
            self.warehouse,
        )

    def ensure(self):
        """Create every bucket directory if needed."""
        for directory in self.directories():
            directory.mkdir(parents=True, exist_ok=True)
        return self


def bucket_paths(root=None):
    return Bucket(root)


def load_yaml(name):
    """Load a YAML file from the repository ``config/`` directory."""
    with (CONFIG_DIR / name).open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}
