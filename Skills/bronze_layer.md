# Skill: Bronze Layer — Raw Ingestion

**Scope:** everything that turns a landing CSV into the bronze layer. This is the
only layer allowed to store raw, unparsed text.

---

## 1. What this layer does

```
landing/inbox/*.csv
        │
        ▼
bronze.articles_raw          (DuckDB table, append-only)
        │
        ▼
bronze/articles_raw.csv      (published artifact in the bucket)
```

It does **not** parse revenue, dates or categories, does not deduplicate by
`article_id`, and does not aggregate. Those belong to silver and gold.

---

## 2. Input contract

- Source: one or more `*.csv` files in `YIPIT_BUCKET/landing/inbox` (or a file
  passed with `python main.py run --file <path>`).
- Encoding: `utf-8-sig` (defensive; the sample has no BOM).
- Header must contain exactly these 10 columns (order is not enforced, names are):

```
article_id, title, company_name, published_date, category, revenue,
summary, url, author, word_count
```

- Missing/extra columns → `ValueError` naming what is missing/extra. The file is
  not loaded.
- Rows with more fields than the header → `ValueError` with the row number.

---

## 3. Table contract — `bronze.articles_raw`

Grain: **one source row per file version**. The same article can appear more
than once (different files or the same file re-delivered); bronze keeps it.

| Column | Type | Notes |
|---|---|---|
| `article_id` … `word_count` | `VARCHAR` | the 10 source columns, untouched |
| `source_file` | `VARCHAR` | file name only (not the full path) |
| `file_hash` | `VARCHAR` | SHA-256 of the file bytes |
| `source_row` | `INTEGER` | 1-based data row (header excluded) |
| `ingested_at` | `TIMESTAMP` | naive UTC timestamp |
| `run_id` | `VARCHAR` | UUID hex per loaded file |
| `pipeline_version` | `VARCHAR` | current constant (`0.1.0`) |

Primary key: `(file_hash, source_row)`.

Why this key:

- The same file delivered twice does not duplicate rows.
- A changed file (same name, new bytes) has a new hash → new rows; the old
  version is preserved for audit/backfill.
- Two different files with the same row numbers never collide.

No `article_id` uniqueness here. That is silver's job.

---

## 4. Idempotency

1. Compute `sha256` of the file.
2. Insert with `ON CONFLICT DO NOTHING` on `(file_hash, source_row)`.
3. Count rows for `file_hash` before and after the insert; report
   `rows_inserted` and `rows_skipped`.
4. Refresh the CSV export.

Re-running the same file must produce:

```
rows read:     750
rows inserted: 0
rows skipped:  750
```

---

## 5. Code map

| File | Responsibility |
|---|---|
| `src/db/schema.sql` | `bronze.articles_raw` DDL |
| `src/build/bronze.py` | `file_sha256`, `read_rows`, `load_articles` |
| `src/build/queries_helpers.py` | `QUERIES` mapping (count/insert SQL) |
| `src/cli.py` | `run` command (processes inbox or `--file`) |
| `tests/test_bronze.py` | idempotency, lineage, header validation, full sample |
| `tests/test_cli.py` | `seed` + `run` end-to-end |

---

## 6. Runbook

```powershell
# one-time setup
python main.py init
python main.py seed

# ingest every CSV in the inbox
python main.py run

# or a single file
python main.py run --file "D:\Temp\YipitDataBucket\landing\inbox\tech_news.csv"

# re-run: inserts 0, skips all rows
python main.py run
```

Verify:

```powershell
python -c "import duckdb; c=duckdb.connect(r'D:\Temp\YipitDataBucket\warehouse\tech_news.duckdb', read_only=True); print(c.execute('select count(*) from bronze.articles_raw').fetchone())"
```

Or open `D:\Temp\YipitDataBucket\bronze\articles_raw.csv`.

Windows console note: `Get-Content` in Windows PowerShell 5.1 may render `£`/`€`
as mojibake. The file itself is UTF-8; verify with Python or an editor.

---

## 7. Export rules

- One CSV per modeled table: `bronze/articles_raw.csv`.
- Written to a temporary file and moved with `os.replace` (atomic on the same
  volume).
- Deterministic order: `file_hash, source_row`.
- `COPY ... (FORMAT CSV, HEADER, DELIMITER ',')`; UTF-8.

---

## 8. Decisions and assumptions

- **Raw is sacred:** no trimming, type casting or normalization in this layer.
- **`source_row` is 1-based** and excludes the header.
- **File name, not path,** is stored in `source_file`; the hash is the identity.
- **Naive UTC** for `ingested_at`; DuckDB `TIMESTAMP` avoids timezone ambiguity.
- **Lifecycle:** `inbox → processing → archive/<run>/` on success; invalid
  files go `processing → failed/` with a `.error.txt`. If the run fails before
  Silver/Gold finish, files stay in `processing/` and are resumed next run.
- **File ledger:** `ops.load` records each new file (`load_key`, `file_hash`,
  `source_file`, `ingested_at`, `run_id`, `pipeline_version`). Duplicate file
  hashes do not create a new load.
- **Explicit header validation** is the schema contract. Schema evolution
  (new columns) will be handled in a later increment, not silently ignored.

---

## 9. Tests that must stay green

- Two-row fixture: insert 2, re-run inserts 0 and skips 2; count stays 2.
- Raw values preserved (`$1.2B`, `N/A`, empty author, `1000.0`).
- Lineage populated: `source_file`, `file_hash`, `source_row == 1`,
  `run_id`, `pipeline_version`.
- Header mismatch rejected.
- Full sample: 750 rows; `ART0002.revenue == "£244,094,488"`;
  `ART0005.revenue == "Not disclosed"`.

Run with `python -m pytest`.

---

## 10. Anti-patterns

- Casting revenue/date/category here.
- Deduplicating or aggregating in bronze.
- Using `article_id` as the bronze primary key (it would hide corrections).
- Dropping rows that fail a future parse; they must remain visible.
- Writing the DuckDB file or CSV into the repository.
- Re-processing a file without the hash/`ON CONFLICT` guard.

---

## 11. Next layer

Parsers (revenue, dates, categories) → `silver.articles`, where rows collapse to
one per `article_id` and parse statuses are attached. Bronze stays untouched.
