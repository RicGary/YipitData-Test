"""Silver build: typed, validated, one row per article.

Reads new/changed bronze articles (incremental by default), applies the parsers
and company resolver, and upserts ``silver.articles`` plus
``ops.article_quality``. A full rebuild is available with ``mode="full"``.

Load-level lineage is represented by create_key/update_key (FKs to ops.load).
Parse/match statuses and flags live in ops.article_quality, not in the wide
analytical row. Exact source row lookup goes through the load key + article_id
in bronze.
"""

from src.build.queries_helpers import QUERIES
from src.build.reference import (
    metadata_path_for,
    reference_fingerprint,
    stored_fingerprint,
    store_fingerprint,
)
from src.config import bucket_paths
from src.db.connection import connect, export_table, init_schemas
from src.parsing.categories import parse_category
from src.parsing.dates import parse_date
from src.parsing.revenue import parse_revenue
from src.resolution.company_matcher import load_resolver

def _parse_word_count(raw):
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return int(float(text))
    except (TypeError, ValueError, OverflowError):
        return None


def build_silver(paths=None, metadata_path=None, mode="incremental"):
    """Build ``silver.articles`` from bronze.

    ``mode="incremental"`` (default) processes only new or newer articles, unless
    the reference data (metadata or YAML configs) changed since the last full
    build; then it rebuilds fully. ``mode="full"`` always rebuilds the table.
    """
    if mode not in {"incremental", "full"}:
        raise ValueError(f"unknown silver build mode: {mode}")

    paths = (paths or bucket_paths()).ensure()
    metadata_file = metadata_path_for(paths, metadata_path)
    resolver = load_resolver(metadata_file)
    fingerprint = reference_fingerprint(metadata_file)

    connection = connect(paths)
    try:
        init_schemas(connection)
        connection.execute(QUERIES["ops_ensure_loads"])

        if mode == "incremental" and stored_fingerprint(connection, "silver") != fingerprint:
            mode = "full"

        source_query = (
            "silver_latest_bronze_articles"
            if mode == "full"
            else "silver_changed_bronze_articles"
        )
        bronze_rows = connection.execute(QUERIES[source_query]).fetchall()

        payload = []
        quality_payload = []
        for row in bronze_rows:
            (
                article_id,
                title,
                company_name_raw,
                published_date_raw,
                category_raw,
                revenue_raw,
                summary,
                url,
                author,
                word_count_raw,
                create_key,
                update_load_key,
            ) = row

            revenue = parse_revenue(revenue_raw)
            published = parse_date(published_date_raw)
            category = parse_category(category_raw)
            company = resolver.resolve(company_name_raw)
            update_key = (
                0 if update_load_key == create_key else update_load_key
            )

            payload.append(
                (
                    article_id,
                    title,
                    company_name_raw,
                    company.company_name,
                    published_date_raw,
                    published.date,
                    category_raw,
                    category.category,
                    revenue_raw,
                    revenue.usd,
                    revenue.currency,
                    revenue.fx_rate,
                    revenue.is_range,
                    revenue.range_low_usd,
                    revenue.range_high_usd,
                    summary,
                    url,
                    author,
                    _parse_word_count(word_count_raw),
                    create_key,
                    update_key,
                )
            )
            quality_payload.append(
                (
                    article_id,
                    revenue.status,
                    published.status,
                    published.ambiguous,
                    published.format,
                    category.status,
                    company.status,
                    company.match_score,
                    company.is_in_metadata,
                )
            )

        if mode == "full" or payload:
            connection.execute("BEGIN")
            try:
                if mode == "full":
                    connection.execute(QUERIES["silver_delete_articles"])
                    connection.execute(QUERIES["ops_quality_delete_all"])
                    connection.execute(QUERIES["ops_log_delete_all"])
                else:
                    connection.execute(QUERIES["silver_create_changed_articles"])
                    connection.executemany(
                        QUERIES["silver_insert_changed_article_id"],
                        [(row[0],) for row in payload],
                    )
                    connection.execute(QUERIES["silver_delete_changed_articles"])
                    connection.execute(QUERIES["ops_quality_delete_changed"])
                    connection.execute(QUERIES["ops_log_delete_changed"])

                if payload:
                    connection.executemany(
                        QUERIES["silver_insert_article"], payload
                    )
                    connection.executemany(
                        QUERIES["ops_quality_insert"], quality_payload
                    )
                    if mode == "full":
                        connection.execute(QUERIES["ops_log_insert_all"])
                    else:
                        connection.execute(QUERIES["ops_log_insert_changed"])
                if mode == "full":
                    store_fingerprint(connection, "silver", fingerprint)
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise

        rows_total = connection.execute(
            "SELECT count(*) FROM silver.articles"
        ).fetchall()[0][0]
        arr_valid = connection.execute(
            "SELECT count(*) FROM ops.article_quality "
            "WHERE arr_parse_status = 'VALID'"
        ).fetchall()[0][0]

        export_path = paths.silver / "articles.csv"
        export_table(
            connection, "silver.articles", export_path, order_by="article_id"
        )

        quality_export = paths.ops / "article_quality.csv"
        log_export = paths.ops / "article_log.csv"
        load_export = paths.ops / "load.csv"
        export_table(
            connection,
            "ops.article_quality",
            quality_export,
            order_by="article_id",
        )
        export_table(
            connection,
            "ops.article_log",
            log_export,
            order_by="article_id",
        )
        export_table(
            connection,
            "ops.load",
            load_export,
            order_by="load_key",
        )
    finally:
        connection.close()

    return {
        "rows": rows_total,
        "changed": len(payload),
        "arr_valid": arr_valid,
        "mode": mode,
        "export_path": export_path,
        "exports": {
            "silver": export_path,
            "article_quality": quality_export,
            "article_log": log_export,
            "load": load_export,
        },
    }
