from pathlib import Path

from src.config import Bucket
from src.db.connection import connect, initialize_warehouse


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

    assert {"bronze", "silver", "gold"} <= schemas
