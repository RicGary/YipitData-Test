# Data Architecture

Status: **complete draft** (all three parts). Open items are listed in section 13.

## 1. Scope

The pipeline turns messy tech-news articles into:

- a queryable model of **company ARR observations over time**;
- the **AI article export** (`ai_articles_enriched.csv`) with embeddings.

Assumption from the assignment: every valid `revenue` value is a reported ARR
observation for the article's company, as of the article's `published_date`.
The source column is named `revenue`; the modeled column is `arr_usd`.

## 2. Layers

The warehouse is a single local DuckDB file with one schema per layer.

| Schema | Role | Rebuilt? |
|---|---|---|
| `bronze` | Raw source rows, as strings, append-only per file | Never rewritten |
| `silver` | One typed, cleaned row per article | Incrementally, or fully on `--full` |
| `gold` | Analytical model: company, article, ARR fact, views | Incrementally, or fully on `--full` |
| `ops` | Load lineage, quality flags, build state, reports | Mixed, see table below |

`ops` holds:

- `ops.load`: one row per ingested file;
- `ops.article_quality`: parse statuses per article;
- `ops.article_log`: lineage and recency per article;
- `ops.unmatched_companies`: company names that did not resolve;
- `ops.build_state`: reference-data fingerprints per layer;
- `ops.schema_version`: version of the derived-table DDL.

Reference inputs (not in the warehouse) live in the bucket and the repository:
`reference/company_metadata.json` and `config/*.yml`.

## 3. Tables and grain

"Grain" is what one row represents.

| Table | Grain | Primary key | Notes |
|---|---|---|---|
| `bronze.articles_raw` | One source row in one file version | `(file_hash, source_row)` | Raw strings. Only layer with `source_row`. |
| `ops.load` | One ingested file | `load_key` | `file_hash` is unique: the same file is never loaded twice. |
| `silver.articles` | One article (latest version) | `article_id` | Typed values; no statuses. |
| `ops.article_quality` | One article | `article_id` | Parse statuses and match flags. |
| `ops.article_log` | One article | `article_id` | `create_key`, `update_key`, `last_modified`. |
| `gold.dim_company` | One resolved company | `company_key` | Metadata plus companies missing from metadata. Ambiguous names get no row. |
| `gold.dim_article` | One article | `article_id` | Article attributes and `company_key`. |
| `gold.fact_arr_observation` | One valid ARR observation per article | `article_id` | Only rows with valid ARR **and** valid date. |
| `ops.unmatched_companies` | One raw name per match status | `(company_name_raw, match_status)` | Operational report. |

Views (not materialized, no CSV):

| View | Grain | Purpose |
|---|---|---|
| `gold.v_article_dates` | One article | Year, quarter, month from `published_date`. |
| `gold.v_latest_arr_per_company` | One company | Most recent ARR observation. |
| `gold.v_quarterly_arr` | One company and quarter | ARR per calendar quarter. |
| `gold.v_arr_observations` | One valid ARR observation | Article and company context for any filter (date, category, industry, threshold). Keeps ambiguous companies. |
| `gold.v_ai_articles` | One article | AI filter used by the export, built on `v_arr_observations`. |

Each modeled table is exported to its own CSV in the bucket (`bronze/`,
`silver/`, `gold/`, `ops/`). The views are derived on demand, so they have no CSV.

## 4. Keys and relationships

```
ops.load (load_key)
   ▲                 ▲ create_key / update_key
   │                 │
bronze.articles_raw ─┘ (file_hash, source_row)
   │ latest version per article_id
   ▼
silver.articles (article_id) ──► ops.article_quality (article_id)
   │                         └──► ops.article_log (article_id)
   ├──► gold.dim_article (article_id) ──► gold.dim_company (company_key)
   └──► gold.fact_arr_observation (article_id) ──► gold.dim_company (company_key)
```

Decisions:

- **`article_id` is the natural key** (string, as in the source). There is no
  surrogate sequence, so an article keeps the same identifier across reloads.
- **`company_key` is a slug of the company name**: lowercase, with every run of
  non-alphanumeric characters replaced by `-` (`Cohere` → `cohere`,
  `Amazon Web Services` → `amazon-web-services`). Names that match metadata use
  the canonical metadata name. Companies absent from metadata keep their name
  and have `is_in_metadata = false`. If two names produce the same key, the
  build fails instead of merging them.
- **One ARR observation per article.** The source gives one revenue value per
  article, so the fact is keyed by `article_id`. An article with an invalid
  revenue or invalid date has no fact row.
- **Lineage is stored once.** `create_key` is the first load that created an
  article; `update_key` is the last load that changed it (`0` = never updated).
  Both point to `ops.load`, so a modeled row never repeats file names or hashes.
- **Ambiguous companies have no `company_key`.** The fact keeps the observation
  with a `NULL` key, and the article is listed in `ops.unmatched_companies`.

## 5. How the query patterns are answered

| Query pattern | Where |
|---|---|
| ARR for a company over time | `gold.fact_arr_observation` joined to `gold.dim_company` on `company_key`, ordered by `as_of_date` |
| Source article of an ARR value | `fact.article_id` → `gold.dim_article` → `silver.articles` (raw `revenue_raw`) → `bronze.articles_raw` (`source_file`, `source_row`) |
| Filter by date, category, industry, ARR | `gold.dim_article` (`published_date`, `category`), `gold.dim_company` (`industry_std`), `fact.arr_usd`; ready-made: `gold.v_ai_articles` |
| Latest ARR per company | `gold.v_latest_arr_per_company` |
| Quarterly ARR | `gold.v_quarterly_arr` |
| Re-run without duplicates | Bronze key `(file_hash, source_row)`, `ops.load.file_hash` unique, and upserts by `article_id` in silver and gold |

## 6. Parsing rules

Parsers live in `src/parsing/`. They are pure functions: input is the raw string,
output is a value plus a status. The raw string is kept by the caller for audit.
Statuses are strings from `src/parsing/parsing_config.py`.

### 6.1 Revenue → `arr_usd` (`revenue.py`)

Output: `status`, `usd` (integer), `currency`, `fx_rate`, `is_range`,
`range_low_usd`, `range_high_usd`.

Steps, in order:

1. **Empty-like values** return a status and no number:
   - `MISSING`: blank, `none`, `null`, `nan`, `-`, `--`;
   - `NOT_AVAILABLE`: `n/a`, `na`, `not available`;
   - `NOT_DISCLOSED`: `not disclosed`, `undisclosed`.
2. **Range split.** The text is split on `-`, `–`, `—` or the word `to`.
   Two parts make a range; more than two, or an empty part, is `PARSE_ERROR`.
3. **Each side is parsed** (`_parse_side`):
   - currency symbol (`$`, `€`, `£`, `¥`) or a three-letter code (`EUR`, `GBP`,
     `JPY`, ...). Symbols and codes come from `config/currencies.yml`.
     Two different currencies on one value is an error;
   - number with thousands commas and decimals (`5,200,000,000`, `5.2`);
   - multiplier as a suffix (`K`, `M`, `B`, `T`) or a word (`million`,
     `billion`, ...). Both at once is an error;
   - the amount is kept as `Decimal`, never as float.
4. **Currency conversion** uses the rates in `config/currencies.yml`:
   - EUR: × 1.1; GBP: × 1.27; JPY: ÷ 150; USD: × 1.
   The rate used is stored with the article (`silver.articles.fx_rate`).
5. **Ranges** become the midpoint of the converted low and high values
   (`arr_usd`), and the bounds are kept in `range_low_usd` / `range_high_usd`.
   If the two sides have different currencies, the value is `PARSE_ERROR`.
6. **Rounding** is half-up to whole USD and the result is an integer.
7. **Zero or negative values** are `PARSE_ERROR`, not valid ARR.

Only `VALID` values enter the fact table.

### 6.2 Date → `published_date` (`dates.py`)

Output: `status`, `date`, `year`, `quarter`, `month`, `ambiguous`, `format`.

Supported families, checked in this order:

| Format | Example | Notes |
|---|---|---|
| ISO date | `2023-05-12` | Exact. |
| ISO timestamp | `2023-05-12T10:00:00` | Only the date part is used. |
| Day, month name, year | `12 May 2023` | English month names, independent of the OS locale. |
| Month name, day, year | `May 12, 2023` | Same. |
| Numeric with `-` | `12-05-2023` | See ambiguity rule below. |
| Numeric with `/` | `05/12/2023` | See ambiguity rule below. |

Numeric dates (ambiguity policy):

1. **Feasibility first.** If one component is greater than 12, only one order is
   possible: `23-08-2023` is day-month-year, `01-23-2023` is month-day-year.
   Both greater than 12 is `INVALID`.
2. **Convention when both are ≤ 12.** `-` means day-month-year (European) and
   `/` means month-day-year (US). These rows are flagged `ambiguous = true` so
   they can be audited.
3. An impossible calendar date (for example `2023-02-30`) is `INVALID`.

Invalid or missing dates are kept in `silver.articles` with
`date_parse_status = INVALID` or `MISSING`, and `published_date` is `NULL`. The
article's ARR is valid but **not placed in time**, so it stays out of the fact
table and the views.

Year, quarter and month are derived from the parsed date.

### 6.3 Category → `category` (`categories.py`)

Output: `status` and the canonical category.

- The mapping lives in `config/categories.yml`: 19 raw labels become 7
  canonical values (`AI_ML`, `DATA_ANALYTICS`, `FINTECH`, `CLOUD`,
  `CYBERSECURITY`, `SOFTWARE`, `SAAS`).
- Matching is case-insensitive and ignores repeated spaces.
- A label not in the mapping is `UNKNOWN`. It is kept visible, not dropped.
- An empty value is `MISSING`.

`category_raw` is always kept in silver.

### 6.4 Company name → `company_key` (`company_matcher.py`)

Resolution is deterministic and runs in this order:

1. **Exact** name in metadata.
2. **Alias** from `config/company_aliases.yml` (for example `AWS` →
   `Amazon Web Services`). The target must exist in metadata, or be the special
   value `AMBIGUOUS`.
3. **Normalized exact**: lowercase, `&` → `and`, punctuation removed, legal
   suffix removed (`Inc`, `Corp`, `Ltd`, `LLC`).
4. **Fuzzy**: string similarity ≥ 0.92 **and** a margin of at least 0.05 over the
   second-best candidate. Otherwise there is no match.
5. Otherwise **`NOT_IN_METADATA`**.

`AMBIGUOUS` (alias target) means the raw string names more than one entity, so it
is deliberately not linked. Example: "The Boring Company / SpaceX".

The metadata file is never rewritten. Inconsistencies in it are reported as
issues (for example `PUBLIC_WITHOUT_TICKER`) and carried into `dim_company`
as `metadata_issues`.

Derived metadata fields:

- `company_age` = year of `published_date` − `founded_year`, when both exist and
  the article is not before the founding year;
- `company_size_category` from `employee_count`:
  - `Small`: fewer than 10,000;
  - `Medium`: 10,000 to 30,000 inclusive;
  - `Large`: more than 30,000.

## 7. Invalid and missing records

The rule for every problem: **keep the row, record the status, and exclude it
only from the outputs that need that value.** Nothing is dropped silently.

### 7.1 File-level problems

These problems stop the whole file, because a wrong structure means the file
cannot be trusted row by row.

| Problem | What happens | Where it is visible |
|---|---|---|
| Missing or extra column in the header | File is rejected before any insert. It moves to `landing/failed/`. | `landing/failed/<file>.error.txt` |
| Row with more fields than the header | File is rejected. | Same as above |
| Row with fewer fields than the header | File is rejected, like an extra field. | Same as above |
| Row with blank `article_id` (or only spaces) | File is rejected. The error lists the row numbers. | Same as above |
| Header only (no data rows) | File loads with 0 rows. | `ops.load` records the file |
| Same file sent twice | Nothing is inserted (the file hash already exists). | `rows_skipped` in the run output |

### 7.2 Row-level problems

Bronze does not judge the content of a row. Each problem below is handled
downstream, in silver and gold.

| Problem | Silver | Gold fact (ARR) | Other |
|---|---|---|---|
| Revenue blank, `none`, `null`, `nan`, `-` | `arr_usd` NULL, status `MISSING` | Not included | |
| Revenue `N/A` / `not available` | `arr_usd` NULL, status `NOT_AVAILABLE` | Not included | |
| Revenue `not disclosed` | `arr_usd` NULL, status `NOT_DISCLOSED` | Not included | |
| Revenue unparseable or ≤ 0 | `arr_usd` NULL, status `PARSE_ERROR` | Not included | |
| Date invalid or impossible | `published_date` NULL, status `INVALID` | Not included (ARR kept in silver) | Not in the views |
| Date missing | `published_date` NULL, status `MISSING` | Not included | |
| Ambiguous numeric date | Date kept, `date_was_ambiguous` = true | Included | Audit flag only |
| Category unknown | `category` NULL, status `UNKNOWN`, `category_raw` kept | Included (ARR and date are valid) | Visible in quality |
| Company not in metadata | Name kept, status `NOT_IN_METADATA` | Included with `is_in_metadata = false` | Listed in `ops.unmatched_companies` |
| Company ambiguous (`AMBIGUOUS` alias) | Status `AMBIGUOUS`, `company_name` NULL | Included with `company_key` NULL | Listed in `ops.unmatched_companies` |
| Metadata inconsistent (e.g. public, no ticker) | Not affected | Not affected | `metadata_issues` in `gold.dim_company` |

Consequences to keep in mind:

- An article with **valid ARR but invalid date** is the most important case. Its
  value is real, but it cannot be placed in time, so it appears in silver and in
  `ops.article_quality` and nowhere else in gold.
- Ambiguous companies stay in the fact so the ARR is not lost.
  `gold.v_arr_observations` keeps them with NULL company fields and the raw
  company name, and `gold.v_ai_articles` is built on that view. Their articles
  therefore enter the AI export when they match the rules (the
  `AI_AMBIGUOUS_COMPANY` test covers this).

### 7.3 Duplicates

| Case | Rule |
|---|---|
| Same `article_id` twice in one file | The row with the higher `source_row` wins. Both stay in bronze. |
| Same `article_id` in a later file | The latest `ingested_at` wins. The earlier version stays in bronze. |
| Same file loaded again | Skipped entirely (file hash). |

Silver takes the winning version per `article_id` (`ROW_NUMBER` over
`ingested_at DESC, source_row DESC`). When the winner changes, `update_key` in
silver and gold points to the load that changed it.

### 7.4 Incomplete rows

Two cases used to be accepted without any status: a blank `article_id` (which
collapsed duplicates under the key `""`) and a row with fewer fields than the
header. Both now reject the **whole file**, for the same reason: a file with a
broken row cannot be trusted row by row.

- **Blank `article_id`**: the file goes to `landing/failed/`, and `.error.txt`
  lists the row numbers (up to 20, then a count). Nothing from the file is loaded.
  To fix it, correct the rows and send the file again. A corrected file has a new
  hash, so it is not skipped as a duplicate.
- **Row with fewer fields**: same outcome, with the row number in `.error.txt`.

A partly good file is never loaded. This keeps the rule simple: a file either
loads completely or not at all.

## 8. Lineage: from an ARR value back to the source row

Silver and gold keep only `create_key` and `update_key` (load ids), not the source
row number. That is deliberate: lineage is stored once, in `ops.load` and
`bronze.articles_raw`, not repeated in every modeled table.

To trace an ARR observation to its source row:

```sql
SELECT
    f.article_id,
    f.arr_usd,
    s.revenue_raw,        -- the original string
    l.source_file,        -- the CSV file that won
    l.file_hash,
    br.source_row         -- the row inside that file
FROM gold.fact_arr_observation f
JOIN silver.articles s ON s.article_id = f.article_id
JOIN ops.article_log g ON g.article_id = f.article_id
JOIN ops.load l
  ON l.load_key = COALESCE(NULLIF(g.update_key, 0), g.create_key)
JOIN bronze.articles_raw br
  ON br.article_id = f.article_id AND br.file_hash = l.file_hash
QUALIFY row_number() OVER (
    PARTITION BY f.article_id ORDER BY br.source_row DESC
) = 1
ORDER BY f.article_id;
```

How it works:

1. The fact gives the article and its ARR.
2. `ops.article_log` gives the load that produced the current version.
3. `ops.load` gives the file of that load.
4. Bronze gives the rows of that file for this article. If the file has the same
   article twice, `QUALIFY` keeps the one with the highest `source_row`, which is
   the one silver used.

Tested on a small bucket: an article sent twice in one file and then updated in a
second file returns the second file and the winning row.

Known limit: the join uses the file hash, so the query finds the **file that won
for the article**, not the file where a losing duplicate was first seen. Both are
still in bronze and can be queried by `article_id`.

## 9. Running reliably

### 9.1 What one run does

`python main.py run` executes these steps in order:

1. **Collect files.** Files in `landing/processing/` first (leftovers from an
   interrupted run), then `landing/inbox/`.
2. **Move to processing.** Each inbox file is moved to `landing/processing/`
   before it is read, so an interrupted run leaves it visible.
3. **Bronze.** The file is hashed and its rows are appended. A new file gets an
   `ops.load` row. A file that fails validation moves to `landing/failed/` with
   an `.error.txt`, and the run continues with the next file.
4. **Silver.** Rebuilt incrementally from the bronze rows that are new or newer
   than silver (or fully, if the reference data changed; see 11).
5. **Gold.** Same incremental logic: only changed articles and companies are
   touched.
6. **Archive.** Processed files move to `landing/archive/<run-time>/`, where
   `<run-time>` is the UTC start time of the run (`2026-12-12_23-48-52`). The
   same clock is used for `ops.load.ingested_at`, so a folder can be matched to
   its load by time. The CSV exports are regenerated.

`python main.py export-ai` is a separate step that loads the embedding model
and writes `gold/ai_articles_enriched.csv`. It is kept out of `run` so ingestion
does not depend on the model.

Similarity search is on demand too. `find_similar_articles` embeds the silver
articles at call time and ranks them by cosine similarity; the vectors are not
stored in the warehouse. Its optional filters (`category`, `industry_std`,
`date_from`, `date_to`, `min_arr`) run first over `gold.v_arr_observations`, so
only matching articles are embedded and ranked. This is the hybrid search. The
AI export persists vectors and each article's top-3 neighbours only in its CSV.

### 9.2 Where a crash leaves things

| Crash point | State after the crash | What the next run does |
|---|---|---|
| While the file is in bronze | File in `processing/`, some bronze rows written | Resumes the file. Rows already written are skipped (same file hash and row number). |
| After bronze, before silver | Bronze complete, silver stale | Silver is incremental from bronze, so it catches up. |
| During silver or gold | That layer rolled back (single transaction) | Rebuilds the missing changes. The fingerprint is stored in the same transaction, so it is never saved for a half-built layer. |
| After gold, before archive | File still in `processing/` | Re-reads the file. Bronze skips every row, silver and gold find nothing new. |
| During export | CSV written to a temporary file first | The old CSV stays until the new one is complete. |

The design rule is that **every step can be repeated**. Re-running does not create
duplicate modeled records: bronze keys are `(file_hash, source_row)`, the file
hash is unique in `ops.load`, and silver and gold upsert by `article_id`. Tests
cover this: `test_gold_rebuild_is_idempotent`, the incremental gold test and the
CLI quarantine tests.

Limit: bronze does not wrap a single file in one transaction. A crash can leave
part of a file in bronze, which is acceptable only because every row is keyed and
the retry completes the set.

### 9.3 Concurrency

DuckDB is single-writer. A second process that writes to the warehouse fails with
a file-lock error (the CLI prints a hint to close other connections, for example
DBeaver). The pipeline does not queue runs. An orchestrator must make sure only
one run starts at a time.

## 10. Backfills and corrections

A correction is an ordinary file. Example: a later batch sends new values for
articles `ART0001`–`ART0005`.

1. Bronze keeps both versions, with their own `ingested_at` and file hash.
2. Silver takes the version with the latest `ingested_at`.
3. Only the changed articles are rewritten in silver and gold. Their `update_key`
   points to the correction's load, so the change is traceable.
4. The views (`latest` and `quarterly`) reflect the corrected values on the next
   query, because they are computed on demand.

Two backfill cases:

- **New data for old periods** (a file with 2019 articles): it is ingested like
  any file. The articles are new, so `create_key` is the new load.
- **Logic change** (for example a new parsing rule): bronze has the raw strings,
  so the whole model can be rebuilt from bronze with `python main.py run --full`
  (or `silver --full` and `gold --full`). No file needs to be sent again.

## 11. Schema and reference changes

| Change | Detected by | Effect |
|---|---|---|
| Structure of a derived table (columns, grain, views) | `SCHEMA_VERSION` in `src/db/connection.py` | Derived tables are dropped and recreated once. Bronze and `ops.load` are kept, so the model is rebuilt from bronze. Bump the number by hand. |
| Company metadata or a YAML config (aliases, categories, currencies) | Fingerprint in `ops.build_state` | Silver and gold rebuild fully. Gold refuses to run on stale silver. |
| Parsing or business logic (no structure change) | Nothing automatic | Run `--full`. `pipeline_version` in `ops.load` records which code loaded each file. |
| Raw file format (new or missing column) | Header check in bronze | File is rejected to `landing/failed/`. Nothing is changed in the warehouse. |

Schema changes never delete raw data, because bronze is the source of truth. The
cost is a full rebuild of silver and gold, which is cheap at this size.

## 12. Moving beyond a local batch

The design keeps the layers and the idempotent steps, so the same logic can run
elsewhere. The mapping below is a design; only the local version is implemented.

| Local (today) | Cloud equivalent | Why |
|---|---|---|
| `landing/` folders | Object storage prefixes (for example `landing/inbox/`) | Files arrive there and are moved after processing. |
| `bronze.articles_raw` in DuckDB | Append-only table in a warehouse or partitioned Parquet (by load date) | Raw data kept as received. |
| Silver and gold in DuckDB | Warehouse tables or dbt models, with `MERGE` on `article_id` | Upserts already keyed by `article_id`. |
| `python main.py <step>` | One orchestrator task per step (ingest per file, silver, gold, export) | Each step is idempotent, so retries are safe. |
| `ops.*` tables | Same tables in the warehouse, plus alerts | Lineage and quality are queryable, not only in logs. |
| Single machine | Scheduled run, one run at a time | Concurrency is controlled by the orchestrator. |

Points an orchestrator must add that the local version does not have:

- **Scheduling and retries** with a backoff, and a single active run per bucket.
- **Data quality alerts**: a jump in `PARSE_ERROR` or `NOT_IN_METADATA` rates,
  or a file rejected to `failed/`.
- **Secrets and configuration** outside the repository (bucket location and
  credentials).
- **Metrics**: rows per run, rows rejected per status, run duration.

Airflow and Docker are not required by the assignment. They are an option for the
orchestrator above, and the CLI is kept independent of them so it works the same
in both places.

## 13. Open items

- **Removed articles**: a row missing from a newer file does not remove the
  article. Adding removal needs a rule for what a missing row means.
- **Parser versioning**: `pipeline_version` is recorded per file, but the
  outputs are not tagged with the version that produced them.
