"""SQL statements used by the build layer.

Keys are stable names; values are the statements. This keeps the SQL in one
place for review/maintenance without hiding it behind a query builder.
"""

QUERIES = {
    # Bronze
    "bronze_count_by_file_hash": """
        SELECT count(*)
        FROM bronze.articles_raw
        WHERE file_hash = ?
    """,
    "bronze_insert_article": """
        INSERT INTO bronze.articles_raw (
            article_id, title, company_name, published_date, category, revenue,
            summary, url, author, word_count,
            source_file, file_hash, source_row, ingested_at, run_id,
            pipeline_version
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT DO NOTHING
    """,
    # Silver
    "silver_latest_bronze_articles": """
        SELECT
            article_id, title, company_name, published_date, category, revenue,
            summary, url, author, word_count,
            source_file, file_hash, source_row, ingested_at, run_id,
            pipeline_version
        FROM (
            SELECT *,
                   ROW_NUMBER() OVER (
                       PARTITION BY article_id
                       ORDER BY ingested_at DESC, source_row DESC
                   ) AS rn
            FROM bronze.articles_raw
        )
        WHERE rn = 1
        ORDER BY article_id
    """,
    "silver_delete_articles": "DELETE FROM silver.articles",
    "silver_insert_article": """
        INSERT INTO silver.articles (
            article_id, title, company_name_raw, company_name,
            company_match_status, company_match_score, company_is_in_metadata,
            published_date_raw, published_date, published_year,
            published_quarter, published_month, date_parse_status,
            date_was_ambiguous, date_format, category_raw, category,
            category_parse_status, revenue_raw, arr_parse_status, arr_usd,
            currency, fx_rate, is_range, range_low_usd, range_high_usd,
            summary, url, author, word_count, source_file, file_hash,
            source_row, ingested_at, run_id, pipeline_version
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """,
}
