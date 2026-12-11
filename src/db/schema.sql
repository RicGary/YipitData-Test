-- Local analytical warehouse: one schema per medallion layer.
-- Bronze is append-only raw data; silver is typed/validated; gold holds the
-- analytical marts.

CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;

-- One row per source row, per file version. Raw strings only; no cleaning,
-- deduplication or aggregation happens here.
CREATE TABLE IF NOT EXISTS bronze.articles_raw (
    article_id       VARCHAR,
    title            VARCHAR,
    company_name     VARCHAR,
    published_date   VARCHAR,
    category         VARCHAR,
    revenue          VARCHAR,
    summary          VARCHAR,
    url              VARCHAR,
    author           VARCHAR,
    word_count       VARCHAR,
    source_file      VARCHAR NOT NULL,
    file_hash        VARCHAR NOT NULL,
    source_row       INTEGER NOT NULL,
    ingested_at      TIMESTAMP NOT NULL,
    run_id           VARCHAR NOT NULL,
    pipeline_version VARCHAR NOT NULL,
    PRIMARY KEY (file_hash, source_row)
);
