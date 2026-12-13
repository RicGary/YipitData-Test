-- Local analytical warehouse: one schema per medallion layer.
-- Bronze is append-only raw data; silver is typed/validated; gold holds the
-- analytical marts. Ops holds load lineage and quality/audit tables.

CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;
CREATE SCHEMA IF NOT EXISTS ops;

-- Tracks the derived-model schema version so a schema change can trigger a
-- one-time rebuild of Silver/Gold instead of failing on old columns.
CREATE TABLE IF NOT EXISTS ops.schema_version (
    version VARCHAR
);

-- One row per loaded file. create_key/update_key in modeled tables point here,
-- so load-level lineage is stored once instead of on every row.
CREATE SEQUENCE IF NOT EXISTS ops.load_key_seq START 1;

CREATE TABLE IF NOT EXISTS ops.load (
    load_key         BIGINT PRIMARY KEY,
    source_file      VARCHAR,
    file_hash        VARCHAR UNIQUE,
    ingested_at      TIMESTAMP,
    run_id           VARCHAR,
    pipeline_version VARCHAR
);

-- Sentinel for "never updated" (update_key = 0) and for safe joins.
INSERT INTO ops.load (
    load_key, source_file, file_hash, ingested_at, run_id, pipeline_version
)
VALUES (
    0, '<none>', '<none>', TIMESTAMP '1970-01-01 00:00:00', '<none>', '<none>'
)
ON CONFLICT DO NOTHING;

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

-- One row per article (latest bronze version). Only core analytical values and
-- the row-level source pointer live here; statuses/flags live in
-- ops.article_quality and load-level lineage in ops.load.
CREATE TABLE IF NOT EXISTS silver.articles (
    article_id        VARCHAR PRIMARY KEY,
    title             VARCHAR,
    company_name_raw  VARCHAR,
    company_name      VARCHAR,
    published_date_raw VARCHAR,
    published_date    DATE,
    category_raw      VARCHAR,
    category          VARCHAR,
    revenue_raw       VARCHAR,
    arr_usd           BIGINT,
    currency          VARCHAR,
    fx_rate           DOUBLE,
    is_range          BOOLEAN,
    range_low_usd     BIGINT,
    range_high_usd    BIGINT,
    summary           VARCHAR,
    url               VARCHAR,
    author            VARCHAR,
    word_count        INTEGER,
    create_key        BIGINT,
    update_key        BIGINT
);

-- One row per layer (silver, gold): fingerprint of the reference inputs the
-- layer was last fully built with. A mismatch triggers a full rebuild.
CREATE TABLE IF NOT EXISTS ops.build_state (
    layer       VARCHAR PRIMARY KEY,
    fingerprint VARCHAR NOT NULL,
    updated_at  TIMESTAMP NOT NULL
);

-- One row per article: parse statuses, ambiguity flags and company match
-- metadata. Kept out of the wide analytical tables.
CREATE TABLE IF NOT EXISTS ops.article_quality (
    article_id              VARCHAR PRIMARY KEY,
    arr_parse_status        VARCHAR,
    date_parse_status       VARCHAR,
    date_was_ambiguous      BOOLEAN,
    date_format             VARCHAR,
    category_parse_status   VARCHAR,
    company_match_status    VARCHAR,
    company_match_score     DOUBLE,
    company_is_in_metadata  BOOLEAN
);

-- One row per article: compact lineage/recency log. create_key/update_key point
-- to ops.load; last_modified is the load timestamp of the effective version.
CREATE TABLE IF NOT EXISTS ops.article_log (
    article_id     VARCHAR PRIMARY KEY,
    create_key     BIGINT,
    update_key     BIGINT,
    last_modified  TIMESTAMP
);

-- One row per resolved company. Metadata companies plus companies absent from
-- the metadata file (is_in_metadata=false). Ambiguous names get no dim row.
CREATE TABLE IF NOT EXISTS gold.dim_company (
    company_key            VARCHAR PRIMARY KEY,
    company_name           VARCHAR NOT NULL,
    is_in_metadata         BOOLEAN NOT NULL,
    industry               VARCHAR,
    industry_std           VARCHAR,
    founded_year           INTEGER,
    headquarters           VARCHAR,
    employee_count         INTEGER,
    is_public              BOOLEAN,
    stock_ticker           VARCHAR,
    company_size_category  VARCHAR,
    metadata_issues        VARCHAR
);

-- One row per article. Date parts are derived from published_date; statuses
-- live in ops.article_quality; lineage is create_key/update_key.
CREATE TABLE IF NOT EXISTS gold.dim_article (
    article_id      VARCHAR PRIMARY KEY,
    title           VARCHAR,
    summary         VARCHAR,
    url             VARCHAR,
    author          VARCHAR,
    word_count      INTEGER,
    company_key     VARCHAR,
    published_date  DATE,
    category        VARCHAR,
    company_age     INTEGER,
    create_key      BIGINT,
    update_key      BIGINT
);

-- Date parts exposed as a view: no redundant columns in dim_article, but
-- year/quarter/month remain queryable for filters and analysis.
CREATE OR REPLACE VIEW gold.v_article_dates AS
SELECT
    article_id,
    published_date,
    EXTRACT(YEAR FROM published_date)::INTEGER AS published_year,
    EXTRACT(QUARTER FROM published_date)::INTEGER AS published_quarter,
    EXTRACT(MONTH FROM published_date)::INTEGER AS published_month
FROM gold.dim_article;

-- One row per valid ARR observation with a valid published_date (an observation
-- without a date cannot be placed in time, so it stays in silver/ops only).
-- Ambiguous companies are kept with a NULL company_key. No statuses or
-- load-level lineage are duplicated here.
CREATE TABLE IF NOT EXISTS gold.fact_arr_observation (
    article_id     VARCHAR PRIMARY KEY,
    company_key    VARCHAR,
    as_of_date     DATE,
    arr_usd        BIGINT,
    is_range       BOOLEAN,
    range_low_usd  BIGINT,
    range_high_usd BIGINT,
    create_key     BIGINT,
    update_key     BIGINT
);

-- Every valid ARR observation with its article and company context, for any
-- filter (date, category, industry, ARR threshold). Observations of ambiguous
-- companies are kept: they have no company row, so company fields are NULL and
-- company_name falls back to the raw name.
CREATE OR REPLACE VIEW gold.v_arr_observations AS
SELECT
    f.article_id, a.title,
    COALESCE(c.company_name, s.company_name_raw) AS company_name,
    f.company_key, a.published_date, a.category, f.arr_usd,
    a.summary, a.url, c.industry, c.industry_std, c.founded_year,
    c.headquarters, c.employee_count, c.is_public, c.stock_ticker,
    a.company_age, c.company_size_category
FROM gold.fact_arr_observation f
JOIN gold.dim_article a ON a.article_id = f.article_id
JOIN silver.articles s ON s.article_id = f.article_id
LEFT JOIN gold.dim_company c ON c.company_key = f.company_key;

-- AI filter for the enriched export: ARR above $50M, published in 2022-2024, and
-- AI by article category or by company industry (either one is enough).
CREATE OR REPLACE VIEW gold.v_ai_articles AS
SELECT
    article_id, title, company_name, published_date, category, arr_usd,
    summary, url, industry, founded_year, headquarters, employee_count,
    is_public, stock_ticker, company_age, company_size_category
FROM gold.v_arr_observations
WHERE (category = 'AI_ML' OR industry_std = 'AI_ML')
  AND published_date BETWEEN DATE '2022-01-01' AND DATE '2024-12-31'
  AND arr_usd > 50000000;

-- If this is more often use, materializing these views as tables could improve performance.
CREATE OR REPLACE VIEW gold.v_latest_arr_per_company AS
WITH ranked AS (
    SELECT
        f.company_key, c.company_name, f.as_of_date, f.arr_usd, f.article_id,
        ROW_NUMBER() OVER (
            PARTITION BY f.company_key
            ORDER BY f.as_of_date DESC,
                     COALESCE(NULLIF(f.update_key, 0), f.create_key) DESC,
                     f.article_id DESC
        ) AS rn
    FROM gold.fact_arr_observation f
    JOIN gold.dim_company c ON c.company_key = f.company_key
    WHERE f.company_key IS NOT NULL
)
SELECT company_key, company_name, as_of_date, arr_usd, article_id
FROM ranked
WHERE rn = 1;

CREATE OR REPLACE VIEW gold.v_quarterly_arr AS
WITH ranked AS (
    SELECT
        f.company_key, c.company_name, f.as_of_date, f.arr_usd, f.article_id,
        date_trunc('quarter', f.as_of_date)::DATE AS quarter_start,
        ROW_NUMBER() OVER (
            PARTITION BY f.company_key, date_trunc('quarter', f.as_of_date)
            ORDER BY f.as_of_date DESC,
                     COALESCE(NULLIF(f.update_key, 0), f.create_key) DESC,
                     f.article_id DESC
        ) AS rn
    FROM gold.fact_arr_observation f
    JOIN gold.dim_company c ON c.company_key = f.company_key
    WHERE f.company_key IS NOT NULL
)
SELECT company_key, company_name, quarter_start, as_of_date, arr_usd,
       article_id
FROM ranked
WHERE rn = 1;

-- Companies that could not be safely resolved (including ambiguous names).
CREATE TABLE IF NOT EXISTS ops.unmatched_companies (
    company_name_raw      VARCHAR,
    match_status          VARCHAR,
    article_count         BIGINT,
    article_ids           VARCHAR,
    first_published_date  DATE,
    last_published_date   DATE,
    PRIMARY KEY (company_name_raw, match_status)
);
