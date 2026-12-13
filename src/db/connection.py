"""DuckDB connection helpers."""

import os
from pathlib import Path

import duckdb

from src.config import bucket_paths

SCHEMA_FILE = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 5

DERIVED_VIEWS = (
    "gold.v_ai_articles",
    "gold.v_arr_observations",
    "gold.v_article_dates",
    "gold.v_latest_arr_per_company",
    "gold.v_quarterly_arr",
)

DERIVED_TABLES = (
    "silver.articles",
    "ops.article_quality",
    "ops.article_log",
    "gold.dim_company",
    "gold.dim_article",
    "gold.fact_arr_observation",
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
    """Create/upgrade the local warehouse schema idempotently.

    The version check runs before the DDL: the DDL creates views over the
    derived tables, and those views would fail against an older table layout.
    On a version change, views are dropped first (DuckDB will not drop a table
    that a view depends on), then the derived tables, then the DDL recreates
    everything. Bronze and ops.load are never dropped.
    """
    connection.execute("CREATE SCHEMA IF NOT EXISTS ops")
    connection.execute("CREATE TABLE IF NOT EXISTS ops.schema_version (version VARCHAR)")

    current = connection.execute(
        "SELECT max(TRY_CAST(version AS INTEGER)) FROM ops.schema_version"
    ).fetchall()[0][0]
    if current != SCHEMA_VERSION:
        for view in DERIVED_VIEWS:
            connection.execute(f"DROP VIEW IF EXISTS {view}")
        for table in DERIVED_TABLES:
            connection.execute(f"DROP TABLE IF EXISTS {table}")

    connection.execute(SCHEMA_FILE.read_text(encoding="utf-8"))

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
