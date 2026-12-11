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

-- One row per article (latest bronze version). Typed fields plus parse/matching
-- diagnostics; raw values are kept for audit. No aggregation happens here.
CREATE TABLE IF NOT EXISTS silver.articles (
    article_id              VARCHAR PRIMARY KEY,
    title                   VARCHAR,
    company_name_raw        VARCHAR,
    company_name            VARCHAR,
    company_match_status    VARCHAR,
    company_match_score     DOUBLE,
    company_is_in_metadata  BOOLEAN,
    published_date_raw      VARCHAR,
    published_date          DATE,
    published_year          INTEGER,
    published_quarter       INTEGER,
    published_month         INTEGER,
    date_parse_status       VARCHAR,
    date_was_ambiguous      BOOLEAN,
    date_format             VARCHAR,
    category_raw            VARCHAR,
    category                VARCHAR,
    category_parse_status   VARCHAR,
    revenue_raw             VARCHAR,
    arr_parse_status        VARCHAR,
    arr_usd                 BIGINT,
    currency                VARCHAR,
    fx_rate                 DOUBLE,
    is_range                BOOLEAN,
    range_low_usd           BIGINT,
    range_high_usd          BIGINT,
    summary                 VARCHAR,
    url                     VARCHAR,
    author                  VARCHAR,
    word_count              INTEGER,
    source_file             VARCHAR,
    file_hash               VARCHAR,
    source_row              INTEGER,
    ingested_at             TIMESTAMP,
    run_id                  VARCHAR,
    pipeline_version        VARCHAR
);
