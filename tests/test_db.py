import re
from pathlib import Path

from src.config import Bucket
from src.db.connection import (
    DERIVED_TABLES,
    DERIVED_VIEWS,
    SCHEMA_FILE,
    connect,
    initialize_warehouse,
)


def test_initialize_creates_database_and_schemas(tmp_path: Path) -> None:
    paths = initialize_warehouse(Bucket(tmp_path / "bucket"))

    assert paths.duckdb_path.is_file()

    connection = connect(paths, read_only=True)
    try:
        schemas = {
            row[0]
            for row in connection.execute(
                "SELECT DISTINCT schema_name FROM information_schema.schemata"
            ).fetchall()
        }
    finally:
        connection.close()

    assert {"bronze", "silver", "gold", "ops"} <= schemas


def test_schema_version_drops_and_rebuilds_derived_tables(tmp_path: Path) -> None:
    bucket = Bucket(tmp_path / "bucket").ensure()
    connection = connect(bucket)
    try:
        connection.execute("CREATE SCHEMA IF NOT EXISTS silver")
        connection.execute(
            "CREATE TABLE silver.articles ("
            "article_id VARCHAR, arr_parse_status VARCHAR)"
        )
        connection.execute(
            "INSERT INTO silver.articles VALUES ('OLD', 'VALID')"
        )
    finally:
        connection.close()

    initialize_warehouse(bucket)

    connection = connect(bucket, read_only=True)
    try:
        columns = [
            row[0]
            for row in connection.execute(
                "DESCRIBE silver.articles"
            ).fetchall()
        ]
        old_rows = connection.execute(
            "SELECT count(*) FROM silver.articles"
        ).fetchone()[0]
        version = connection.execute(
            "SELECT version FROM ops.schema_version"
        ).fetchall()
    finally:
        connection.close()

    assert "create_key" in columns
    assert "update_key" in columns
    assert "arr_parse_status" not in columns
    assert old_rows == 0
    assert version == [("5",)]


def test_schema_version_rebuilds_dim_company_and_views(tmp_path: Path) -> None:
    bucket = initialize_warehouse(Bucket(tmp_path / "bucket"))
    connection = connect(bucket)
    try:
        connection.execute("DELETE FROM ops.schema_version")
        connection.execute("INSERT INTO ops.schema_version VALUES ('4')")
        connection.execute("DROP VIEW gold.v_ai_articles")
        connection.execute("DROP TABLE gold.dim_company")
        connection.execute(
            "CREATE TABLE gold.dim_company (company_key VARCHAR, legacy_column INTEGER)"
        )
        connection.execute("INSERT INTO gold.dim_company VALUES ('old', 1)")
    finally:
        connection.close()

    initialize_warehouse(bucket)

    connection = connect(bucket, read_only=True)
    try:
        columns = [row[0] for row in connection.execute("DESCRIBE gold.dim_company").fetchall()]
        rows = connection.execute("SELECT count(*) FROM gold.dim_company").fetchone()[0]
        view_ok = connection.execute("SELECT count(*) FROM gold.v_ai_articles").fetchone()[0]
    finally:
        connection.close()

    assert "legacy_column" not in columns
    assert "company_size_category" in columns
    assert rows == 0
    assert view_ok == 0


def test_derived_lists_match_schema() -> None:
    ddl = SCHEMA_FILE.read_text(encoding="utf-8")
    created = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+\.\w+)", ddl))
    views = set(re.findall(r"CREATE OR REPLACE VIEW (\w+\.\w+)", ddl))

    assert set(DERIVED_TABLES) <= created
    modeled = {
        name for name in created if name.split(".")[0] in ("silver", "gold")
    }
    assert modeled <= set(DERIVED_TABLES)
    assert set(DERIVED_VIEWS) == views


def test_repeated_init_does_not_drop_derived_data(tmp_path: Path) -> None:
    bucket = initialize_warehouse(Bucket(tmp_path / "bucket"))

    connection = connect(bucket)
    try:
        connection.execute(
            "INSERT INTO silver.articles (article_id) VALUES ('KEEP')"
        )
    finally:
        connection.close()

    initialize_warehouse(bucket)

    connection = connect(bucket, read_only=True)
    try:
        rows = connection.execute(
            "SELECT article_id FROM silver.articles"
        ).fetchall()
        versions = connection.execute(
            "SELECT version FROM ops.schema_version"
        ).fetchall()
    finally:
        connection.close()

    assert rows == [("KEEP",)]
    assert versions == [("5",)]
