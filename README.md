# Tech News → ARR Observations

Local batch pipeline that turns messy technology-news articles into queryable
company ARR observations, with lineage back to the source row. It is the
implementation of the YipitData Data Engineering assignment (July 2026).

> **Status:** the non-bonus requirements are implemented: ingestion, cleaning,
> company resolution, the gold model, the AI article export with embeddings, and
> the industry filter. Semantic search (bonus) is not implemented yet. See
> `CHECKLIST.md` for the open items.

Documentation:

- `docs/DATA_ARCHITECTURE.md`: data model, grain, keys, parsing rules, invalid
  records, lineage, run/crash behavior, backfills, schema changes, cloud path.
- `docs/RUNNING.md`: runbook with per-module checks, DBeaver queries, and the
  expected numbers.
- `CHECKLIST.md`: assignment checklist and reviewer findings.

## System requirements

- **Windows 10/11** with PowerShell (commands below are PowerShell).
- **Python 3.13.** The `fastembed` dependency (ONNX runtime) has no wheel for
  Python 3.14 or 3.15 yet.
- **Disk:** a few hundred MB for the virtualenv, plus about 90 MB for the
  embedding model, downloaded once on the first `export-ai`.
- **Internet:** only for the first `export-ai` (model download from Hugging Face).
- **Memory:** small. The sample runs in a few seconds; the model is loaded only
  during `export-ai`.
- **DuckDB is single-writer.** Close DBeaver or any other program holding
  `warehouse\tech_news.duckdb` before running the pipeline.

## Installation

```powershell
py -3.13 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

The data bucket lives **outside** the repository. It defaults to
`D:\Temp\YipitDataBucket`; change it with the `YIPIT_BUCKET` environment
variable:

```powershell
$env:YIPIT_BUCKET = "D:\Temp\MyBucket"
```

## Commands

```powershell
python main.py init          # create bucket folders and DuckDB schemas
python main.py seed          # copy the sample CSV and metadata into the bucket
python main.py run           # ingest inbox CSVs, then incremental silver and gold
python main.py run --full    # same, with a full silver and gold rebuild
python main.py silver        # incremental silver from existing bronze
python main.py gold          # incremental gold from existing silver
python main.py export-ai     # write gold/ai_articles_enriched.csv (loads the model)
python main.py info          # show paths, schemas and inbox files
```

## How to regenerate every output

From an empty bucket, with the sample data:

```powershell
python main.py init
python main.py seed
python main.py run
python main.py export-ai
```

`run` does not create the AI export, because loading the embedding model is slow
and the tests call `run` many times. Run `export-ai` after every `run` that
changes the data.

To rebuild everything from bronze (after a parsing or config change):

```powershell
python main.py run --full
python main.py export-ai
```

Files move through the landing folders:

```
landing\inbox\        new CSVs (input)
landing\processing\   file being processed (resumed if a run was interrupted)
landing\archive\<run> processed files; <run> is the UTC start time of the run
landing\failed\       rejected files, with a .error.txt explaining why
```

A file is rejected as a whole when its header is wrong, a row has extra or
missing fields, or a row has no `article_id`. Other problems (bad revenue, bad
date, unknown category, unmatched company) do not reject the file: the row is
kept with a status. See `docs/DATA_ARCHITECTURE.md` section 7.

## Outputs

All outputs are in the bucket (`D:\Temp\YipitDataBucket` by default), one CSV per
modeled table:

| File | Grain | Contents |
|---|---|---|
| `bronze/articles_raw.csv` | one source row per file version | raw strings and lineage |
| `silver/articles.csv` | one article | typed values |
| `gold/dim_company.csv` | one company | metadata and company attributes |
| `gold/dim_article.csv` | one article | title, date, category, company age |
| `gold/fact_arr_observation.csv` | one valid ARR observation | `arr_usd`, range bounds, company key |
| `gold/ai_articles_enriched.csv` | one AI article | required AI export, with `embedding` |
| `ops/article_quality.csv` | one article | parse and match statuses |
| `ops/article_log.csv` | one article | create/update keys and `last_modified` |
| `ops/load.csv` | one loaded file | file hash, timestamp, run id |
| `ops/unmatched_companies.csv` | one unresolved name and status | article count and ids |

Views (`gold.v_*`) are computed on demand and have no CSV.

Copies of the required outputs for submission are in `outputs/`:
`ai_articles_enriched.csv` at the top, and the modeled tables in folders that
mirror the bucket (`bronze/`, `silver/`, `gold/`, `ops/`). After a rebuild,
refresh them from the bucket:

```powershell
$src = "D:\Temp\YipitDataBucket"; $dst = ".\outputs"
Copy-Item "$src\gold\ai_articles_enriched.csv" "$dst\ai_articles_enriched.csv"
foreach ($f in "bronze\articles_raw.csv", "silver\articles.csv",
    "gold\dim_company.csv", "gold\dim_article.csv", "gold\fact_arr_observation.csv",
    "ops\article_quality.csv", "ops\article_log.csv", "ops\load.csv",
    "ops\unmatched_companies.csv") {
    Copy-Item "$src\$f" "$dst\$f"
}
```

`ai_articles_enriched.csv` contains articles that match all three rules:

- the article category is `AI_ML`, **or** the company industry is `AI/ML`;
- published between 2022-01-01 and 2024-12-31 (inclusive);
- valid ARR above $50,000,000.

Articles of companies marked `AMBIGUOUS` are included when they match the rules,
with `company_name` set to the raw name.

## Example queries

The warehouse is `warehouse\tech_news.duckdb`. Open it with DBeaver (disconnect
it before running the pipeline) or with Python in read-only mode:

```python
import duckdb
c = duckdb.connect(r"D:\Temp\YipitDataBucket\warehouse\tech_news.duckdb", read_only=True)
print(c.sql("SELECT ... ").fetchall())
```

**ARR over time for one company** (the main use case):

```sql
SELECT as_of_date, arr_usd, article_id
FROM gold.fact_arr_observation f
JOIN gold.dim_company c ON c.company_key = f.company_key
WHERE c.company_name = 'SpaceX'
ORDER BY as_of_date;
```

**Source article of an ARR value** (lineage from the fact to the raw CSV row):

```sql
SELECT f.article_id, f.arr_usd, s.revenue_raw, a.title, l.source_file
FROM gold.fact_arr_observation f
JOIN silver.articles s ON s.article_id = f.article_id
JOIN gold.dim_article a ON a.article_id = f.article_id
JOIN ops.article_log g ON g.article_id = f.article_id
JOIN ops.load l ON l.load_key = COALESCE(NULLIF(g.update_key, 0), g.create_key)
WHERE f.article_id = 'ART0001';
```

The full query, with the row number inside the file, is in
`docs/DATA_ARCHITECTURE.md` section 8.

**Filter by industry** (view `gold.v_arr_observations`):

```sql
SELECT article_id, company_name, published_date, arr_usd
FROM gold.v_arr_observations
WHERE industry_std = 'AI_ML'
  AND published_date >= DATE '2023-01-01'
ORDER BY arr_usd DESC;
```

**Filter by date, category, and ARR threshold:**

```sql
SELECT article_id, company_name, published_date, category, arr_usd
FROM gold.v_arr_observations
WHERE published_date BETWEEN DATE '2022-01-01' AND DATE '2024-12-31'
  AND category = 'AI_ML'
  AND arr_usd > 50000000;
```

**Latest ARR per company, and quarterly ARR:**

```sql
SELECT * FROM gold.v_latest_arr_per_company ORDER BY arr_usd DESC;
SELECT * FROM gold.v_quarterly_arr ORDER BY company_name, quarter_start;
```

**Unresolved company names:**

```sql
SELECT * FROM ops.unmatched_companies ORDER BY article_count DESC;
```

## Tests

```powershell
python -m pytest -q
```

Current suite: **202 tests**, all passing. Tests use temporary buckets, so they do
not touch `D:\Temp\YipitDataBucket`.

Coverage (measured with `pytest-cov`, which is in `requirements.txt`):

```powershell
python -m pytest --cov=src --cov-report=term-missing
```

Total: **87%**. The lowest coverage is in `src/cli.py` (64%), where the
`silver`, `gold`, `info` and `export-ai` commands are not exercised by tests, and
in `src/build/ai_export.py`, where the real embedding model is not loaded in
tests (a fake embedder is used).

Per-file test commands and manual checks are in `docs/RUNNING.md`.

## Project layout

```
.
├─ src/
│  ├─ cli.py               # commands: init, seed, run, silver, gold, export-ai, info
│  ├─ config.py            # bucket paths and config loading
│  ├─ build/
│  │  ├─ bronze.py         # raw ingestion, lineage, file validation
│  │  ├─ silver.py         # typed articles, incremental upsert
│  │  ├─ gold.py           # dimensions, ARR fact, views, exports
│  │  ├─ ai_export.py      # ai_articles_enriched.csv with embeddings
│  │  ├─ reference.py      # fingerprint of metadata and config
│  │  └─ queries_helpers.py  # SQL for the build steps
│  ├─ parsing/             # revenue, dates, categories, shared vocabulary
│  ├─ resolution/          # company matching (exact, alias, fuzzy)
│  └─ db/
│     ├─ connection.py     # DuckDB connection, schema versioning
│     └─ schema.sql        # tables and views
├─ config/                 # currencies, categories, company aliases
├─ Samples/                # sample CSV, metadata and assignment PDF
├─ tests/
├─ docs/
├─ CHECKLIST.md
├─ main.py
└─ requirements.txt
```

## Next steps

- Bonus: semantic search (`find_similar_articles`, cosine similarity, hybrid
  DuckDB search, `top_similar_articles`).
- Decide where the required CSVs go in the repository (see `CHECKLIST.md`).
- Optional: Airflow and Docker, as the orchestration described in the Data
  Architecture document. They are not required by the assignment.
