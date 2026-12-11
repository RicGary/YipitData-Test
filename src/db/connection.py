"""DuckDB connection helpers."""

import os
from pathlib import Path

import duckdb

from src.config import bucket_paths

SCHEMA_FILE = Path(__file__).with_name("schema.sql")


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
    """Create the bronze/silver/gold schemas idempotently."""
    connection.execute(SCHEMA_FILE.read_text(encoding="utf-8"))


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
