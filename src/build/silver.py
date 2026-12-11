"""Silver build: typed, validated, one row per article.

Reads the latest bronze version of each ``article_id``, applies the parsers and
company resolver, and replaces ``silver.articles`` (full refresh). Raw values and
lineage are kept next to the parsed values and statuses.
"""

from src.build.queries_helpers import QUERIES
from src.config import bucket_paths
from src.db.connection import connect, export_table, init_schemas
from src.parsing.categories import parse_category
from src.parsing.dates import parse_date
from src.parsing.parsing_config import VALID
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


def build_silver(paths=None, metadata_path=None):
    """Rebuild ``silver.articles`` from bronze and refresh the CSV export."""
    paths = (paths or bucket_paths()).ensure()
    resolver = load_resolver(metadata_path)

    connection = connect(paths)
    try:
        init_schemas(connection)
        bronze_rows = connection.execute(
            QUERIES["silver_latest_bronze_articles"]
        ).fetchall()

        payload = []
        arr_valid = 0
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
                source_file,
                file_hash,
                source_row,
                ingested_at,
                run_id,
                pipeline_version,
            ) = row

            revenue = parse_revenue(revenue_raw)
            published = parse_date(published_date_raw)
            category = parse_category(category_raw)
            company = resolver.resolve(company_name_raw)

            if revenue.status == VALID:
                arr_valid += 1

            payload.append(
                (
                    article_id,
                    title,
                    company_name_raw,
                    company.company_name,
                    company.status,
                    company.match_score,
                    company.is_in_metadata,
                    published_date_raw,
                    published.date,
                    published.year,
                    published.quarter,
                    published.month,
                    published.status,
                    published.ambiguous,
                    published.format,
                    category_raw,
                    category.category,
                    category.status,
                    revenue_raw,
                    revenue.status,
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
                    source_file,
                    file_hash,
                    source_row,
                    ingested_at,
                    run_id,
                    pipeline_version,
                )
            )

        connection.execute("BEGIN")
        try:
            connection.execute(QUERIES["silver_delete_articles"])
            if payload:
                connection.executemany(QUERIES["silver_insert_article"], payload)
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise

        export_path = paths.silver / "articles.csv"
        export_table(
            connection, "silver.articles", export_path, order_by="article_id"
        )
    finally:
        connection.close()

    return {
        "rows": len(payload),
        "arr_valid": arr_valid,
        "export_path": export_path,
    }
