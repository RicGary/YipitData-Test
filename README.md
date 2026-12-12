# Tech News → ARR Observations

Local batch pipeline that turns messy technology-news articles into queryable
company ARR observations, with full lineage back to the source article.

This repository is the implementation of the YipitData Data Engineering
assignment (July 2026). The pipeline is local-first and will be orchestrated by
Airflow, but every stage is runnable and testable without Airflow.

> **Status:** bronze, silver and gold layers are implemented with incremental
> builds by default. See `CHECKLIST.md` for the remaining non-bonus items and
> reviewer findings. Next: Data Architecture Document, AI export/embeddings,
> then Airflow + Docker.

## Project layout

```
.
├─ src/
│  ├─ config.py          # bucket paths
│  ├─ cli.py             # init / seed / run / silver / gold / info
│  ├─ build/
│  │  ├─ bronze.py       # raw ingestion + CSV export
│  │  ├─ silver.py       # typed articles + incremental upsert
│  │  ├─ gold.py         # dims, fact and views
│  │  └─ queries_helpers.py  # SQL mapping for build
│  ├─ parsing/
│  │  ├─ revenue.py      # revenue/ARR normalization
│  │  ├─ dates.py        # date normalization + ambiguity flags
│  │  ├─ categories.py   # 19 raw labels -> 7 canonical values
│  │  └─ parsing_config.py  # shared statuses, month map, grammar
│  ├─ resolution/
│  │  └─ company_matcher.py  # alias, normalized and fuzzy company matching
│  └─ db/
│     ├─ connection.py   # DuckDB connection
│     └─ schema.sql      # bronze / silver / gold / ops schemas + tables
├─ config/
│  ├─ currencies.yml     # currency symbols + USD conversion factors
│  ├─ categories.yml     # category taxonomy
│  └─ company_aliases.yml  # raw company names -> canonical / AMBIGUOUS
├─ tests/
│  ├─ test_bronze.py
│  ├─ test_cli.py
│  ├─ test_config.py
│  ├─ test_db.py
│  ├─ test_revenue.py
│  ├─ test_dates.py
│  ├─ test_categories.py
│  ├─ test_company_matcher.py
│  ├─ test_silver.py
│  └─ test_gold.py
├─ docs/
│  └─ RUNNING.md         # runbook: commands, tests, manual checks
├─ CHECKLIST.md          # remaining non-bonus items + reviewer findings
├─ main.py               # entry point
├─ requirements.txt
├─ .gitignore
└─ README.md
```

## Data bucket

All generated data lives **outside** the repository, in a bucket controlled by
the `YIPIT_BUCKET` environment variable:

```
D:\Temp\YipitDataBucket\        # default
├─ landing\inbox\               # new CSV batches land here
├─ landing\processing\          # file claimed by the current run
├─ landing\archive\<run>\       # successfully processed files
├─ landing\failed\              # invalid files + .error.txt (quarantine)
├─ reference\                   # company_metadata.json
├─ bronze\                      # raw-layer artifacts
├─ silver\                      # typed/validated artifacts
├─ gold\                        # modeled tables + ai_articles_enriched.csv
├─ ops\                         # unmatched/quality artifacts
└─ warehouse\tech_news.duckdb   # local analytical database
```

Layers are also DuckDB schemas (`bronze`, `silver`, `gold`, `ops`). The folders
hold the published artifacts and make lineage/audit inspectable without a query
engine.

## Setup

Python 3.11+.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Commands

```powershell
python main.py init          # create bucket folders + DuckDB schemas
python main.py seed          # copy the sample CSV/metadata into the bucket
python main.py run           # ingest + incremental silver/gold
python main.py run --full    # ingest + full silver/gold rebuild
python main.py silver        # incremental silver from existing bronze
python main.py silver --full # full silver rebuild
python main.py gold          # incremental gold from existing silver
python main.py gold --full   # full gold rebuild
python main.py info          # show paths, schemas and inbox files
```

`seed` places:

- `Samples/tech_news.csv` → `landing/inbox/tech_news.csv`
- `Samples/company_metadata.json` → `reference/company_metadata.json`

To use a different bucket:

```powershell
$env:YIPIT_BUCKET = "D:\Temp\MyBucket"
python main.py init
```

## Bronze layer

`python main.py run` processes every `*.csv` in `landing/inbox` (or a single
file with `--file`) and:

- appends the rows to `bronze.articles_raw`;
- refreshes `bronze/articles_raw.csv`.

Contract:

- **Grain:** one row per source row, per file version (`file_hash` +
  `source_row`).
- **Raw only:** every source field stays `VARCHAR`; no parsing, dedupe or
  aggregation.
- **Lineage:** `source_file`, `file_hash`, `source_row`, `ingested_at`, `run_id`,
  `pipeline_version`.
- **Idempotent:** re-running the same file inserts 0 rows and reports all rows as
  skipped.
- Then rebuilds `silver.articles` (see below).

Example output:

```
file:          tech_news.csv
rows read:     750
rows inserted: 750
rows skipped:  0
export:        D:\Temp\YipitDataBucket\bronze\articles_raw.csv
run id:        ...
```

The full table is also exported to
`D:\Temp\YipitDataBucket\bronze\articles_raw.csv`, which can be opened in
Excel/VS Code.

> **DuckDB is single-writer.** If DBeaver (or another process) has
> `warehouse/tech_news.duckdb` open, `python main.py run` fails with
> "file is already open". Disconnect the DBeaver connection, run the pipeline,
> then reconnect.

## Revenue / ARR parser

`src/parsing/revenue.py` normalizes the raw revenue column:

- currencies and rates come from `config/currencies.yml` (USD, EUR ×1.1,
  GBP ×1.27, JPY ÷150 by default);
- suffix/word multipliers: `K/M/B/T` and `thousand/million/billion/trillion`;
- ranges (`$10M - $20M`) via midpoint;
- statuses: `VALID`, `MISSING`, `NOT_AVAILABLE`, `NOT_DISCLOSED`,
  `PARSE_ERROR`;
- `Decimal` with half-up rounding, returning integers in USD.

It is not wired to the CLI yet; the silver build will consume it. The full
sample reconciles to 558 valid observations, 192 non-values and 0 parse errors.

To add a currency or change a rate, edit `config/currencies.yml`:

```yaml
currencies:
  USD:
    symbol: "$"
    multiply: "1"
  JPY:
    symbol: "¥"
    divide: "150"
```

The parser validates the config at import time. Statuses, multipliers and the
number grammar live in `src/parsing/parsing_config.py`, so the parser modules
contain only logic.

## Date parser

`src/parsing/dates.py` normalizes the six date families found in the source
(ISO, ISO timestamp, `DD Mon YYYY`, `Month DD, YYYY`, numeric `-` and numeric
`/`) and returns `date`, `year`, `quarter`, `month`, `ambiguous` and `format`.

Numeric dates are resolved by **feasibility first** (a component > 12 fixes the
order), then by separator convention when both are ≤ 12 (`-` = D-M-Y,
`/` = M-D-Y). Ambiguous rows are flagged. Month names use an explicit English
map, independent of the OS locale.

Full sample: 750 valid dates, 0 invalid, 106 ambiguous.

## Category parser

`src/parsing/categories.py` maps the 19 raw labels to 7 canonical values from
`config/categories.yml`:

| Canonical | Raw labels |
|---|---|
| `AI_ML` | Artificial Intelligence, AI/ML, AI & ML, Machine Learning |
| `DATA_ANALYTICS` | Big Data, Analytics, Data Analytics |
| `FINTECH` | Financial Technology, FinTech, Finance |
| `CLOUD` | Cloud Computing, Cloud, Cloud Services |
| `CYBERSECURITY` | Cybersecurity, InfoSec, Security |
| `SOFTWARE` | Software, Enterprise Software |
| `SAAS` | SaaS |

Statuses: `VALID`, `MISSING`, `UNKNOWN`. Unknown labels are returned with
`UNKNOWN` and `category=None`, so they stay visible instead of being dropped.
Full sample: 750 valid, 0 unknown, 0 missing.

## Company resolution

`src/resolution/company_matcher.py` matches article company names against the
metadata using, in order: exact name, alias, normalized exact, fuzzy (score
≥ 0.92, unique best, margin ≥ 0.05), otherwise unmatched.

`config/company_aliases.yml` covers the sample alias variants, including
`xAI`/`SpaceXSI` → SpaceX, and marks `The Boring Company / SpaceX` as
`AMBIGUOUS` (never auto-linked). xAI was absorbed by SpaceX in Feb 2026 and
rebranded SpaceXSI in Jul 2026; the rollup follows the current corporate
structure even though the sample articles are from 2020–2024.

Statuses: `EXACT`, `ALIAS`, `FUZZY`, `AMBIGUOUS`, `NOT_IN_METADATA`, `MISSING`.
The metadata is not rewritten: public/ticker contradictions are returned as
`issues` (9 companies in the sample).

Full sample (750 rows, 46 distinct names):

- `EXACT` 665
- `ALIAS` 63
- `AMBIGUOUS` 3
- `NOT_IN_METADATA` 19 (Cohere, Mistral AI, Perplexity AI, Hugging Face)
- `FUZZY` 0

Unmatched and ambiguous companies stay visible for the gold unmatched report.

## Silver layer

`src/build/silver.py` reads **new or newer** bronze articles (incremental by
default), applies the three parsers and the company resolver, and upserts
`silver.articles` only for those article_ids. It then exports
`silver/articles.csv`.

- Grain: one row per `article_id`; `article_id` is the primary key.
- Raw values stay next to typed values.
- Date parts (`year`, `quarter`, `month`) are derived from `published_date` in
  queries/marts; only the date is stored.
- Parse/match statuses and flags live in `ops.article_quality` (one row per
  article), keeping the analytical row narrow.
- Load-level lineage lives in `ops.load`; `silver.articles` keeps
  `create_key` and `update_key`. `ops.article_log` exposes those keys plus
  `last_modified` (the effective load timestamp) per article.
- Invalid files (bad header/extra row fields) are moved to `landing/failed`
  with a `.error.txt`; the run continues with the remaining files.
- Files move `inbox → processing` before parsing and `processing →
  archive/<run>` only after silver/gold succeed. If the run fails, files stay in
  `processing` and are resumed on the next run.
- Only `arr_parse_status = 'VALID'` (in `ops.article_quality`) produces an
  `arr_usd`; the others remain visible with their status.
- Incremental is the default: re-running the same batch changes 0 rows.
- `--full` rebuilds the whole table; use it after a parser/config logic change.

Full sample (750 rows):

| Check | Result |
|---|---|
| `arr_parse_status = VALID` | 558 |
| `MISSING` / `NOT_AVAILABLE` / `NOT_DISCLOSED` | 66 / 41 / 85 |
| `date_parse_status = VALID` | 750 |
| `date_was_ambiguous` | 106 |
| `category_parse_status = VALID` | 750 |
| `EXACT` / `ALIAS` / `AMBIGUOUS` / `NOT_IN_METADATA` | 665 / 63 / 3 / 19 |

Example output of `python main.py run`:

```
processing:     tech_news.csv -> tech_news.csv
rows read:     750
rows inserted: 0
rows skipped:  750
silver rows:    750
silver changed: 0
silver export:  D:\Temp\YipitDataBucket\silver\articles.csv
gold dim_company:  25
gold dim_article:  750
gold fact_arr:     558
gold unmatched:    5
gold changed:      0
archived:      1 file(s) -> D:\Temp\YipitDataBucket\landing\archive\<run>
```

> DuckDB is single-writer. Disconnect DBeaver (or any process holding the
> database) before running.

## Gold layer

`src/build/gold.py` builds the analytical model from silver and exports one CSV
per table. It is **incremental by default**:

- changed articles = silver rows that are new or newer than `gold.dim_article`;
- only those article_ids are replaced in `dim_article` and `fact`;
- `dim_company` (25 rows) and the unmatched report are small and refreshed
  fully;
- latest/quarterly are **views**, computed on demand from the fact — no
  materialization or incremental maintenance.

`--full` rebuilds the whole model; use it after a company alias, taxonomy, rate
or other logic/config change.

| Table | Grain | Rows |
|---|---|---|
| `gold.dim_company` | one per resolved company (metadata + external) | 25 |
| `gold.dim_article` | one per article | 750 |
| `gold.fact_arr_observation` | one per valid ARR observation | 558 |
| `gold.v_latest_arr_per_company` | **view**, one per company (on demand) | 25 |
| `gold.v_quarterly_arr` | **view**, one per company × quarter (on demand) | 307 |
| `gold.v_article_dates` | **view**, article date parts (on demand) | 750 |
| `ops.unmatched_companies` | one per unresolved raw name | 5 |
| `ops.article_quality` | one per article (parse/match audit) | 750 |
| `ops.article_log` | one per article (create/update keys + last_modified) | 750 |
| `ops.load` | one per loaded file (lineage) | 2 (sentinel + sample) |

Key points:

- `company_key` is a slug (`openai`, `spacex`, `amazon-web-services`).
- Metadata companies have `is_in_metadata=true`; companies absent from the
  metadata (`Cohere`, `Mistral AI`, `Perplexity AI`, `Hugging Face`) get dim rows
  with `is_in_metadata=false` and null metadata fields.
- `company_age` lives in `dim_article`; `company_size_category` in
  `dim_company`.
- Statuses/flags (`arr_parse_status`, `company_match_status`, `date_parse_status`,
  etc.) live in `ops.article_quality`; the fact is valid-only and the dim is
  status-free.
- Lineage: `ops.load` stores `source_file`, `file_hash`, `ingested_at`,
  `run_id` and `pipeline_version` once per file; rows keep `create_key` and
  `update_key`.
- `fact_arr_observation` keeps all 558 valid observations. The 3 observations
  from `The Boring Company / SpaceX` are kept with `company_key=NULL`, so
  nothing is silently dropped; they are excluded from the company-level
  latest/quarterly views.
- The fact stores only the measure/range and keys: `revenue_raw`, `currency` and
  `fx_rate` are audited via `silver.articles` (`article_id`), not duplicated.
- Latest/quarterly views are deterministic: latest by
  `as_of_date DESC, effective load key DESC, article_id DESC`.
- Exports: `gold/dim_company.csv`, `dim_article.csv`,
  `fact_arr_observation.csv`, `ops/unmatched_companies.csv`,
  `ops/article_quality.csv`, `ops/article_log.csv` and `ops/load.csv`.
  Views are not materialized or exported.
- The AI export (`ai_articles_enriched.csv`) and embeddings are the next stage.

Rebuild only gold:

```powershell
python main.py gold         # incremental
python main.py gold --full  # full rebuild
```

## Scalability

The local pipeline is incremental by design, not a full-refresh wrapper:

- **Bronze** is append-only and content-addressed by `file_hash`; re-dropping a
  file is a no-op. It is the replay/backfill source.
- **Silver** processes only new/newer bronze articles and replaces just those
  `article_id`s (staging table + scoped delete/insert). Statuses go to
  `ops.article_quality`; load lineage to `ops.load` + `create_key`/`update_key`.
- **Gold** processes only changed articles; `fact` is scoped by article.
  Latest/quarterly are views, so they are only computed when queried.
- **Full rebuild** is opt-in (`--full`) for logic/config changes (parser, alias,
  taxonomy, rate).
- **Backfills** replay files into bronze; a corrected article gets a newer
  `load_key` and flows through the incremental path.
- **Schema changes** are tracked in `ops.schema_version`; a version change
  drops/recreates Silver/Gold derived tables (Bronze is preserved) and the next
  run rebuilds them.
- **Cloud path:** object storage landing + manifest, partitioned silver by
  ingest date, fact partitioned by `as_of_date`, warehouse `MERGE`/partition
  overwrite instead of row deletes, Airflow sensors/triggers and a
  transform-version watermark for controlled full rebuilds.

The current scale chain is `DELETE`/`INSERT` scoped by keys on DuckDB; the same
keys and staging-table pattern map directly to `MERGE`/partition overwrite in a
cloud warehouse.

## Tests

```powershell
python -m pytest
```

See `docs/RUNNING.md` for per-file test commands, manual module checks and
DuckDB/DBeaver inspection.

## Next steps

1. Data Architecture Document (incremental model, backfills, schema changes, cloud path).
2. Semantic search + `ai_articles_enriched.csv` (embedding/top_similar).
3. Airflow DAG + Docker Compose.
4. Optional dashboard.
