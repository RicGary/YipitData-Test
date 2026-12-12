"""DuckDB connection helpers."""

import os
from pathlib import Path

import duckdb

from src.config import bucket_paths

SCHEMA_FILE = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 5

DERIVED_TABLES = (
    "silver.articles",
    "ops.article_quality",
    "ops.article_log",
    "gold.dim_article",
    "gold.fact_arr_observation",
    "gold.latest_arr_per_company",
    "gold.quarterly_arr",
    "ops.unmatched_companies",
    "ops.build_state",
)


def connect(paths=None, read_only=False):
    """Open the local warehouse, creating the bucket on first write."""
    paths = paths or bucket_paths()
    if not read_only:
        paths.ensure()
    connection = duckdb.connect(str(paths.duckdb_path), read_only=read_only)
    if not read_only:
        connection.execute("PRAGMA threads=4")
    return connection


def init_schemas(connection):
    """Create/upgrade the local warehouse schema idempotently."""
    ddl = SCHEMA_FILE.read_text(encoding="utf-8")
    connection.execute(ddl)

    current = connection.execute(
        "SELECT max(TRY_CAST(version AS INTEGER)) FROM ops.schema_version"
    ).fetchall()[0][0]
    if current != SCHEMA_VERSION:
        # Schema change: derived layers can be rebuilt from bronze, so
        # drop/recreate them once. Bronze and ops.load are preserved.
        for table in DERIVED_TABLES:
            connection.execute(f"DROP TABLE IF EXISTS {table}")
        connection.execute(ddl)

    # Keep exactly one version row; duplicated stale rows caused the migration
    # check to see an old version and drop derived tables on every call.
    connection.execute("DELETE FROM ops.schema_version")
    connection.execute(
        "INSERT INTO ops.schema_version (version) VALUES (?)",
        [str(SCHEMA_VERSION)],
    )


def initialize_warehouse(paths=None):
    """Create the bucket directories and DuckDB schemas."""
    paths = (paths or bucket_paths()).ensure()
    connection = connect(paths)
    try:
        init_schemas(connection)
    finally:
        connection.close()
    return paths


def export_table(connection, table, path, order_by=None):
    """Write a table to CSV through a temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    if temporary.exists():
        temporary.unlink()

    query = f"SELECT * FROM {table}"
    if order_by:
        query += f" ORDER BY {order_by}"

    target = temporary.as_posix().replace("'", "''")
    connection.execute(
        f"COPY ({query}) TO '{target}' (FORMAT CSV, HEADER, DELIMITER ',')"
    )
    os.replace(temporary, path)
