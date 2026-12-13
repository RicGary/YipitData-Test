"""Bronze ingestion: append raw article rows with lineage.

Bronze stores exactly what arrived, as text. No parsing, no deduplication by
article and no aggregation: those belong to silver and gold.
"""

import csv
import hashlib
import uuid
from datetime import datetime, timezone
from pathlib import Path

from src.build.queries_helpers import QUERIES
from src.config import bucket_paths
from src.db.connection import connect, export_table, init_schemas

PIPELINE_VERSION = "0.1.0"

EXPECTED_COLUMNS = (
    "article_id",
    "title",
    "company_name",
    "published_date",
    "category",
    "revenue",
    "summary",
    "url",
    "author",
    "word_count",
)


def file_sha256(path):
    """Compute the SHA-256 hash of a file, this is the fingerprint used for idempotency"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_rows(path):
    """Read the source CSV. Any structural or key problem rejects the whole file.

    A wrong header, an extra or missing field, or a row without ``article_id``
    raises ``ValueError``; nothing from the file is loaded.
    """
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = tuple(reader.fieldnames or ())
        missing = [column for column in EXPECTED_COLUMNS if column not in fieldnames]
        extra = [column for column in fieldnames if column not in EXPECTED_COLUMNS]

        if missing or extra:
            raise ValueError(
                f"{path.name}: unexpected columns; missing={missing}, extra={extra}"
            )

        rows = []
        blank_ids = []
        for row_number, row in enumerate(reader, start=1):
            if None in row:
                raise ValueError(f"{path.name}: row {row_number} has extra fields")
            if None in row.values():
                raise ValueError(f"{path.name}: row {row_number} has fewer fields")
            if not (row["article_id"] or "").strip():
                blank_ids.append(row_number)
            rows.append((row_number, row))

    if blank_ids:
        shown = ", ".join(str(number) for number in blank_ids[:20])
        more = f" (and {len(blank_ids) - 20} more)" if len(blank_ids) > 20 else ""
        raise ValueError(
            f"{path.name}: {len(blank_ids)} row(s) without article_id: {shown}{more}"
        )
    return rows


def load_articles(path, paths=None):
    """Append one CSV file to bronze and refresh the CSV export.

    Idempotent by (file_hash, source_row): loading the same file again inserts
    nothing and reports the rows as skipped.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)

    paths = (paths or bucket_paths()).ensure()
    file_hash = file_sha256(path)
    rows = read_rows(path)
    run_id = uuid.uuid4().hex
    ingested_at = datetime.now(timezone.utc).replace(tzinfo=None)

    connection = connect(paths)
    try:
        init_schemas(connection)

        before = connection.execute(
            QUERIES["bronze_count_by_file_hash"],
            [file_hash],
        ).fetchall()[0][0]

        if before == 0:
            connection.execute(
                QUERIES["ops_load_insert"],
                [path.name, file_hash, ingested_at, run_id, PIPELINE_VERSION],
            )

        payload = [
            (
                row.get("article_id"),
                row.get("title"),
                row.get("company_name"),
                row.get("published_date"),
                row.get("category"),
                row.get("revenue"),
                row.get("summary"),
                row.get("url"),
                row.get("author"),
                row.get("word_count"),
                path.name,
                file_hash,
                row_number,
                ingested_at,
                run_id,
                PIPELINE_VERSION,
            )
            for row_number, row in rows
        ]
        if payload:
            connection.executemany(QUERIES["bronze_insert_article"], payload)

        after = connection.execute(
            QUERIES["bronze_count_by_file_hash"],
            [file_hash],
        ).fetchall()[0][0]

        export_path = paths.bronze / "articles_raw.csv"
        export_table(
            connection,
            "bronze.articles_raw",
            export_path,
            order_by="file_hash, source_row",
        )
    finally:
        connection.close()

    inserted = after - before
    return {
        "file": path,
        "file_hash": file_hash,
        "run_id": run_id,
        "rows_read": len(rows),
        "rows_inserted": inserted,
        "rows_skipped": len(rows) - inserted,
        "export_path": export_path,
    }
