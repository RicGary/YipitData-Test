# Tech News → ARR Observations

Local batch pipeline that turns messy technology-news articles into queryable
company ARR observations, with full lineage back to the source article.

This repository is the implementation of the YipitData Data Engineering
assignment (July 2026). The pipeline is local-first and will be orchestrated by
Airflow, but every stage is runnable and testable without Airflow.

> **Status:** bronze ingestion, parsers, company resolution and the silver layer
> are implemented. Gold is the next step.

## Project layout

```
.
├─ src/
│  ├─ config.py          # bucket paths
│  ├─ cli.py             # init / seed / run / silver / info
│  ├─ build/
│  │  ├─ bronze.py       # raw ingestion + CSV export
│  │  ├─ silver.py       # typed articles + full refresh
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
│     └─ schema.sql      # bronze / silver / gold schemas + tables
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
│  └─ test_silver.py
├─ docs/
│  └─ RUNNING.md         # runbook: commands, tests, manual checks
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
├─ reference\                   # company_metadata.json
├─ bronze\                      # raw-layer artifacts
├─ silver\                      # typed/validated artifacts
├─ gold\                        # modeled tables + ai_articles_enriched.csv
└─ warehouse\tech_news.duckdb   # local analytical database
```

Layers are also DuckDB schemas (`bronze`, `silver`, `gold`). The folders hold
the published artifacts and make lineage/audit inspectable without a query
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
python main.py init    # create bucket folders + DuckDB schemas
python main.py seed    # copy the sample CSV/metadata into the bucket
python main.py run     # ingest bronze + build silver
python main.py silver  # rebuild silver from existing bronze
python main.py info    # show paths, schemas and inbox files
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

`src/build/silver.py` reads the latest bronze version of each `article_id`,
applies the three parsers and the company resolver, and replaces
`silver.articles` (full refresh). It then exports
`silver/articles.csv`.

- Grain: one row per `article_id`; `article_id` is the primary key.
- Raw values and lineage stay next to parsed values and statuses.
- Only `arr_parse_status = 'VALID'` produces an `arr_usd`; the others remain
  visible with their status.
- `date_parse_status`, `category_parse_status`, `company_match_status`,
  `company_match_score` and `company_is_in_metadata` support filters/audit.
- Re-running is idempotent: the table is rebuilt, not appended.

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
rows read:     750
rows inserted: 0
rows skipped:  750
silver rows:   750
silver export: D:\Temp\YipitDataBucket\silver\articles.csv
```

> DuckDB is single-writer. Disconnect DBeaver (or any process holding the
> database) before running.

## Tests

```powershell
python -m pytest
```

See `docs/RUNNING.md` for per-file test commands, manual module checks and
DuckDB/DBeaver inspection.

## Next steps

1. Gold dims/fact/marts and the AI export.
2. Reconciliation manifest and quality checks.
3. Airflow DAG + Docker Compose, then semantic search and the optional dashboard.
