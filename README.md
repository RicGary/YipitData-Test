# Tech News → ARR Observations

Local batch pipeline that turns messy technology-news articles into queryable
company ARR observations, with full lineage back to the source article.

This repository is the implementation of the YipitData Data Engineering
assignment (July 2026). The pipeline is local-first and will be orchestrated by
Airflow, but every stage is runnable and testable without Airflow.

> **Status:** bronze ingestion is implemented (raw CSV → `bronze.articles_raw` →
> `bronze/articles_raw.csv`). Parsers and the silver/gold builds are the next steps.

## Project layout

```
.
├─ src/
│  ├─ config.py          # bucket paths
│  ├─ cli.py             # init / seed / run / info
│  ├─ build/
│  │  └─ bronze.py       # raw ingestion + CSV export
│  └─ db/
│     ├─ connection.py   # DuckDB connection
│     └─ schema.sql      # bronze / silver / gold schemas + tables
├─ tests/
│  ├─ test_bronze.py
│  ├─ test_cli.py
│  ├─ test_config.py
│  └─ test_db.py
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
python main.py run     # ingest inbox CSVs into bronze + export CSV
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

## Tests

```powershell
python -m pytest
```

## Next steps

1. Revenue/date/category parsers.
2. Company identity resolution.
3. Silver typing/validation, gold dims/fact/marts.
4. Reconciliation manifest and quality checks.
5. Airflow DAG + Docker Compose, then semantic search and the optional dashboard.
