"""Gold build: dimensions, ARR fact and analytical marts from silver."""

import re

from src.build.queries_helpers import QUERIES
from src.build.reference import (
    metadata_path_for,
    reference_fingerprint,
    stored_fingerprint,
    store_fingerprint,
)
from src.config import bucket_paths
from src.db.connection import connect, export_table, init_schemas
from src.resolution.company_matcher import load_company_metadata


def _slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _industry_std(industry):
    if not industry:
        return None
    return re.sub(r"[^A-Z0-9]+", "_", industry.upper()).strip("_")


def _size_category(employee_count):
    if employee_count is None:
        return None
    if employee_count < 10_000:
        return "Small"
    if employee_count <= 30_000:
        return "Medium"
    return "Large"


def _company_rows(metadata, unmatched_names):
    rows = []

    for name, company in metadata.items():
        rows.append(
            (
                _slugify(name),
                name,
                True,
                company.industry,
                _industry_std(company.industry),
                company.founded_year,
                company.headquarters,
                company.employee_count,
                company.is_public,
                company.stock_ticker,
                _size_category(company.employee_count),
                ";".join(company.issues) if company.issues else None,
            )
        )

    for name in unmatched_names:
        rows.append(
            (
                _slugify(name),
                name,
                False,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
            )
        )

    keys = [row[0] for row in rows]
    if len(keys) != len(set(keys)):
        raise ValueError("company_key collision in gold.dim_company")

    return sorted(rows, key=lambda row: row[1])


def build_gold(paths=None, metadata_path=None, mode="incremental"):
    """Build the gold tables and CSV exports from silver.

    ``mode="incremental"`` (default) updates only articles newer than gold and
    only the companies/quarters affected by them. ``mode="full"`` rebuilds the
    whole model (use after a logic/config change).
    """
    if mode not in {"incremental", "full"}:
        raise ValueError(f"unknown gold build mode: {mode}")

    paths = (paths or bucket_paths()).ensure()
    metadata_file = metadata_path_for(paths, metadata_path)
    metadata = load_company_metadata(metadata_file)
    fingerprint = reference_fingerprint(metadata_file)

    connection = connect(paths)
    try:
        init_schemas(connection)

        if stored_fingerprint(connection, "silver") != fingerprint:
            raise ValueError(
                "silver was built with different reference data; "
                "run `python main.py silver` before gold"
            )
        if mode == "incremental" and stored_fingerprint(connection, "gold") != fingerprint:
            mode = "full"

        unmatched_names = [
            row[0]
            for row in connection.execute(
                QUERIES["gold_select_unmatched_names"]
            ).fetchall()
        ]
        company_rows = _company_rows(metadata, unmatched_names)

        connection.execute("BEGIN")
        try:
            if mode == "full":
                for key in (
                    "gold_delete_fact",
                    "gold_delete_dim_article",
                    "gold_delete_unmatched",
                    "gold_delete_companies",
                ):
                    connection.execute(QUERIES[key])

                connection.executemany(
                    QUERIES["gold_insert_company"], company_rows
                )
                connection.execute(QUERIES["gold_insert_dim_article"])
                connection.execute(QUERIES["gold_insert_fact"])
                connection.execute(QUERIES["gold_insert_unmatched"])
                changed = connection.execute(
                    "SELECT count(*) FROM silver.articles"
                ).fetchall()[0][0]
                store_fingerprint(connection, "gold", fingerprint)
            else:
                # The dimension is small; refresh it fully so new external
                # companies are available to the changed-article queries.
                connection.execute(QUERIES["gold_delete_companies"])
                connection.executemany(
                    QUERIES["gold_insert_company"], company_rows
                )

                connection.execute(QUERIES["gold_create_changed_articles"])

                changed = connection.execute(
                    "SELECT count(*) FROM _changed_gold_articles"
                ).fetchall()[0][0]

                if changed:
                    connection.execute(
                        QUERIES["gold_incremental_delete_dim_article"]
                    )
                    connection.execute(
                        QUERIES["gold_incremental_insert_dim_article"]
                    )
                    connection.execute(QUERIES["gold_incremental_delete_fact"])
                    connection.execute(QUERIES["gold_incremental_insert_fact"])

                # Unmatched is a small operational report; full refresh is fine.
                connection.execute(QUERIES["gold_delete_unmatched"])
                connection.execute(QUERIES["gold_insert_unmatched"])

            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise

        exports = {
            "dim_company": paths.gold / "dim_company.csv",
            "dim_article": paths.gold / "dim_article.csv",
            "fact_arr_observation": paths.gold / "fact_arr_observation.csv",
            "unmatched_companies": paths.ops / "unmatched_companies.csv",
        }

        export_table(
            connection,
            "gold.dim_company",
            exports["dim_company"],
            order_by="company_key",
        )
        export_table(
            connection,
            "gold.dim_article",
            exports["dim_article"],
            order_by="article_id",
        )
        export_table(
            connection,
            "gold.fact_arr_observation",
            exports["fact_arr_observation"],
            order_by="article_id",
        )
        export_table(
            connection,
            "ops.unmatched_companies",
            exports["unmatched_companies"],
            order_by="company_name_raw",
        )

        tables = (
            "gold.dim_company",
            "gold.dim_article",
            "gold.fact_arr_observation",
            "ops.unmatched_companies",
        )
        counts = {
            table: connection.execute(
                f"SELECT count(*) FROM {table}"
            ).fetchall()[0][0]
            for table in tables
        }
    finally:
        connection.close()

    return {
        "counts": counts,
        "changed": changed,
        "mode": mode,
        "exports": exports,
    }
