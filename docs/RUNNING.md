# Running and Testing

Operational runbook for the local pipeline. Commands are PowerShell (Windows);
run them from the repository root.

---

## 1. Setup

Python 3.13 is required (the `fastembed` dependency has no wheel for 3.14 or 3.15).

```powershell
py -3.13 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

The data bucket defaults to `D:\Temp\YipitDataBucket`. Override it with:

```powershell
$env:YIPIT_BUCKET = "D:\Temp\MyBucket"
```

---

## 2. Pipeline commands

| Command | What it does |
|---|---|
| `python main.py init` | Creates bucket folders + DuckDB schemas/tables |
| `python main.py seed` | Copies `Samples/tech_news.csv` to `landing/inbox` and `company_metadata.json` to `reference` |
| `python main.py run` | Ingests every inbox CSV into bronze, then runs incremental silver + gold |
| `python main.py run --full` | Same, but fully rebuilds silver and gold |
| `python main.py silver` | Incremental `silver.articles` build from existing bronze |
| `python main.py silver --full` | Full silver rebuild |
| `python main.py gold` | Incremental gold build from existing silver |
| `python main.py gold --full` | Full gold rebuild |
| `python main.py export-ai` | Writes `gold/ai_articles_enriched.csv` with embeddings (loads the model; run after `run`) |
| `python main.py info` | Shows bucket path, schemas and inbox files |
| `python main.py --help` | Lists commands |

Typical first run:

```powershell
python main.py init
python main.py seed
python main.py run
```

Expected `run` output (first time):

```
processing:    tech_news.csv -> tech_news.csv
file:          tech_news.csv
rows read:     750
rows inserted: 750
rows skipped:  0
export:        D:\Temp\YipitDataBucket\bronze\articles_raw.csv
run id:        ...
silver rows:    750
silver changed: 750
silver export:  D:\Temp\YipitDataBucket\silver\articles.csv
gold dim_company:  25
gold dim_article:  750
gold fact_arr:     558
gold unmatched:    5
gold changed:      750
archived:      1 file(s) -> D:\Temp\YipitDataBucket\landing\archive\<run>
```

Second run (same file re-dropped) is idempotent for bronze and incremental for
silver/gold:

```
processing:    tech_news.csv -> tech_news.csv
file:          tech_news.csv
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

Rebuild silver only:

```powershell
python main.py silver
```

```
silver rows:    750
silver changed: 0
silver export:  D:\Temp\YipitDataBucket\silver\articles.csv
```

Rebuild gold only (after silver exists):

```powershell
python main.py gold
```

```
gold dim_company:  25
gold dim_article:  750
gold fact_arr:     558
gold unmatched:    5
gold changed:      0
gold export dir:   D:\Temp\YipitDataBucket\gold
```

Force a full rebuild after a parser/alias/taxonomy/rate change:

```powershell
python main.py silver --full
python main.py gold --full
# or both in one go:
python main.py run --full
```

> **DuckDB is single-writer.** Disconnect DBeaver (or any process holding
> `warehouse/tech_news.duckdb`) before running `run`/`silver`/`gold`; reconnect
> afterwards. The CLI prints a hint if the file is locked.

Process one file instead of the whole inbox:

```powershell
python main.py run --file "D:\Temp\YipitDataBucket\landing\inbox\tech_news.csv"
```

---

## 3. Tests per file

Run from the repository root:

```powershell
python -m pytest -q
```

Current suite: **209 tests**. Coverage (`pytest-cov`, in `requirements.txt`):

```powershell
python -m pytest --cov=src --cov-report=term-missing
```

Measured total: 88%. Lowest: `src/cli.py` (64%), where the `silver`, `gold`,
`info` and `export-ai` commands are not tested. The embedding modules use a fake
embedder in tests, so the real model is not loaded.

| Test file | Command | Covers |
|---|---|---|
| `tests/test_config.py` | `python -m pytest tests/test_config.py -q` | Bucket paths, directory creation, `YIPIT_BUCKET` |
| `tests/test_db.py` | `python -m pytest tests/test_db.py -q` | DuckDB connection + schemas |
| `tests/test_bronze.py` | `python -m pytest tests/test_bronze.py -q` | Raw ingestion, lineage, header validation, idempotency, 750 rows |
| `tests/test_revenue.py` | `python -m pytest tests/test_revenue.py -q` | Formats, currencies, ranges, missing statuses, full-sample reconciliation |
| `tests/test_dates.py` | `python -m pytest tests/test_dates.py -q` | Six families, ambiguity policy, invalid dates, 750 rows |
| `tests/test_categories.py` | `python -m pytest tests/test_categories.py -q` | 19 raw labels → 7 canonical, unknown/missing, full sample |
| `tests/test_company_matcher.py` | `python -m pytest tests/test_company_matcher.py -q` | Exact/alias/fuzzy, ambiguous, unmatched, metadata issues, full sample |
| `tests/test_silver.py` | `python -m pytest tests/test_silver.py -q` | Typed columns, statuses, ranges, idempotency, full sample |
| `tests/test_gold.py` | `python -m pytest tests/test_gold.py -q` | Dims, fact, latest/quarterly views, unmatched, idempotency, full sample |
| `tests/test_ai_export.py` | `python -m pytest tests/test_ai_export.py -q` | AI export columns, embeddings (fake embedder), empty export |
| `tests/test_semantic.py` | `python -m pytest tests/test_semantic.py -q` | `find_similar_articles`, hybrid filters (category/date/ARR), empty result, `top_similar` excludes self, AI export neighbours |
| `tests/test_reference.py` | `python -m pytest tests/test_reference.py -q` | Metadata fingerprint rebuild, stale-silver refusal, invalid-date fact rule |
| `tests/test_cli.py` | `python -m pytest tests/test_cli.py -q` | `init` / `seed` / `run` / `silver` / `gold` CLI flow, archive folder naming |

Single test or single parameter:

```powershell
python -m pytest tests/test_revenue.py::test_full_sample_reconciliation -q
python -m pytest tests/test_dates.py::test_full_sample_dates -q
python -m pytest tests/test_silver.py::test_full_sample_silver -q
python -m pytest tests/test_gold.py -q
```

Tests use temporary buckets (`tmp_path`), so they do not touch
`D:\Temp\YipitDataBucket`.

### Test batches in `landing/inbox`

The bucket inbox contains ready-to-run batches:

| File | Purpose |
|---|---|
| `01_normal.csv` | 3 valid articles (USD/EUR/JPY) |
| `02_messy.csv` | range, `Not disclosed`, `75000.0M USD`, invalid date, unknown category, ambiguous company, malformed revenue |
| `03_correction.csv` | corrects `ART9001` (update_key) and adds `ART9009` |
| `04_bad_header.csv` | missing `word_count`; moved to `landing/failed` |
| `05_bad_row.csv` | extra field; moved to `landing/failed` |
| `06_empty.csv` | header only; creates a load row, no articles |
| `07_duplicate.csv` | same `article_id` twice; last source row wins |

Files with a row that has no `article_id`, or fewer fields than the header, are
rejected as a whole and moved to `landing/failed` with the row numbers in
`.error.txt`.

The totals of a run depend on everything in the bucket, so they are not fixed
here. For the sample alone, see section 6.

After a successful run, valid files are in `landing/archive/<run>/`; invalid
files are in `landing/failed/`; `landing/processing/` is empty. If a run fails
before Silver/Gold complete, files remain in `processing/` and are resumed by
the next `run`.

In the real bucket, the sample `tech_news.csv` and any other inbox CSV also
process, so totals depend on what is there.

---

## 4. Manual checks per module

### Revenue / ARR

```powershell
python -c "from src.parsing.revenue import parse_revenue; print(parse_revenue('£244,094,488'))"
```

```
Revenue(status='VALID', usd=310000000, currency='GBP', fx_rate=1.27, ...)
```

Other useful values (no `$`, to avoid PowerShell interpolation):
`75000.0M USD` → 75,000,000,000; `Not disclosed` → status `NOT_DISCLOSED`.

> PowerShell expands `$` inside double-quoted commands. For dollar amounts, use a
> small `.py` file or a here-string:
>
> ```powershell
> @'
> from src.parsing.revenue import parse_revenue
> print(parse_revenue("$90.2M - $99.8M"))
> '@ | python -
> ```

### Dates

```powershell
python -c "from src.parsing.dates import parse_date; print(parse_date('23-08-2023'))"
```

```
ParsedDate(status='VALID', date=datetime.date(2023, 8, 23), year=2023, quarter=3, month=8, ambiguous=False, format='NUMERIC_DASH')
```

Also check `01-23-2023` (M-D-Y) and `04-05-2021` (`ambiguous=True`).

### Categories

```powershell
python -c "from src.parsing.categories import parse_category; print(parse_category('AI/ML'))"
```

```
ParsedCategory(status='VALID', category='AI_ML')
```

Also check `Unknown` → `status='UNKNOWN'`.

### Company resolution

```powershell
python -c "from src.config import SAMPLES_DIR; from src.resolution.company_matcher import load_resolver; r=load_resolver(SAMPLES_DIR/'company_metadata.json'); print(r.resolve('AWS'))"
```

```
CompanyMatch(status='ALIAS', company_name='Amazon Web Services', match_score=1.0, is_in_metadata=True)
```

Also check `The Boring Company / SpaceX` → `AMBIGUOUS`, `Cohere` →
`NOT_IN_METADATA`, and `xAI` → `ALIAS SpaceX`.

#### Adding company aliases

Edit `config/company_aliases.yml`:

```yaml
aliases:
  "Some Raw Name": "Existing Metadata Name"
  "xAI": "SpaceX"          # xAI/SpaceXSI roll up to SpaceX
```

Rules:

- The target must exist in `company_metadata.json` (case-sensitive), unless it is
  `AMBIGUOUS`.
- Keys are normalized (case, punctuation, legal suffix), so `"Nvidia"` and
  `"NVIDIA Corporation"` can point to the same target.
- Conflicting mappings for the same normalized key raise an error at load.
- After editing, rebuild silver: `python main.py silver` (or `run`).
- Mapping a distinct company to another changes ARR semantics; document the
  rollup assumption if you do it.

Current sample: `xAI` (6 rows) and `SpaceXSI` (0 rows) roll up to SpaceX —
xAI was absorbed by SpaceX in Feb 2026 and rebranded SpaceXSI in Jul 2026.
Counts: `EXACT` 665, `ALIAS` 63, `AMBIGUOUS` 3, `NOT_IN_METADATA` 19.

### Bronze

```powershell
python main.py run
```

Inspect the artifact: `D:\Temp\YipitDataBucket\bronze\articles_raw.csv`.

### Silver

```powershell
python main.py silver
```

Inspect the artifacts: `silver/articles.csv`, `ops/article_quality.csv`,
`ops/article_log.csv`, `ops/load.csv`.

### Gold

```powershell
python main.py gold
```

```
gold dim_company:  25
gold dim_article:  750
gold fact_arr:     558
gold unmatched:    5
gold export dir:   D:\Temp\YipitDataBucket\gold
```

Artifacts: `gold/dim_company.csv`, `gold/dim_article.csv`,
`gold/fact_arr_observation.csv`, `ops/unmatched_companies.csv`,
`ops/article_quality.csv`, `ops/article_log.csv` and `ops/load.csv`.
Latest/quarterly are views (`gold.v_latest_arr_per_company`,
`gold.v_quarterly_arr`) computed on demand; they are not exported.
`gold.v_article_dates` exposes `published_year`, `published_quarter` and
`published_month` derived from `published_date`.

---

## 5. Inspect with DuckDB / DBeaver

DBeaver setup: **Database → New Database Connection → DuckDB**, URL/path
`D:/Temp/YipitDataBucket/warehouse/tech_news.duckdb`.

Useful queries:

```sql
-- objects
SELECT table_schema, table_name
FROM information_schema.tables
WHERE table_schema IN ('bronze', 'silver', 'gold', 'ops');

-- bronze row count
SELECT count(*) FROM bronze.articles_raw;

-- silver sample
SELECT s.article_id, s.company_name, s.published_date, s.category,
       q.arr_parse_status, s.arr_usd
FROM silver.articles s
JOIN ops.article_quality q ON q.article_id = s.article_id
LIMIT 20;

-- lineage: load keys and load metadata
SELECT s.article_id, s.create_key, s.update_key, l.source_file, l.ingested_at
FROM silver.articles s
LEFT JOIN ops.load l
  ON l.load_key = COALESCE(NULLIF(s.update_key, 0), s.create_key)
LIMIT 20;

-- date parts (view)
SELECT article_id, published_date, published_year, published_quarter,
       published_month
FROM gold.v_article_dates
LIMIT 20;

-- gold: ARR over time
SELECT f.as_of_date, c.company_name, f.arr_usd
FROM gold.fact_arr_observation f
JOIN gold.dim_company c ON c.company_key = f.company_key
WHERE c.company_name = 'SpaceX'
ORDER BY f.as_of_date;

-- gold: latest per company
SELECT company_name, as_of_date, arr_usd
FROM gold.v_latest_arr_per_company
ORDER BY arr_usd DESC;

-- gold: unmatched
SELECT * FROM ops.unmatched_companies ORDER BY company_name_raw;

-- reconciliation
SELECT arr_parse_status, count(*) FROM ops.article_quality GROUP BY 1 ORDER BY 1;
SELECT company_match_status, count(*) FROM ops.article_quality GROUP BY 1 ORDER BY 1;
SELECT count(*) FROM ops.article_quality WHERE date_was_ambiguous;
```

If DBeaver is connected, the pipeline cannot write. Disconnect the connection
before `run`/`silver`/`gold`, then reconnect and refresh (`F5`).

Command-line query (DBeaver disconnected):

```powershell
python -c "import duckdb; c=duckdb.connect('D:/Temp/YipitDataBucket/warehouse/tech_news.duckdb', read_only=True); print(c.execute('select count(*) from silver.articles').fetchone())"
```

---

## 6. Current expected numbers

| Check | Expected |
|---|---|
| Python tests | 209 passed |
| Bronze rows | 750 |
| Silver rows | 750 |
| `ops.article_quality` rows | 750 |
| `ops.article_log` rows | 750 (create/update keys + last_modified) |
| `ops.load` rows | 2 (sentinel + sample) |
| Schema version | 5 |
| Gold companies | 25 (21 from metadata + 4 not in metadata) |
| Gold fact observations (`gold.v_arr_observations`) | 558 (3 with company_key NULL, from `The Boring Company / SpaceX`) |
| Observations by `industry_std` | AI_ML 85, DATA_ANALYTICS 170, CLOUD_COMPUTING 133, SAAS 55, CYBERSECURITY 52, FINTECH 44, NULL 19 (16 observations from 4 companies not in metadata + 3 ambiguous) |
| AI export (`ai_articles_enriched.csv`) | 122 articles |
| Gold latest / quarterly (views, on demand) | 25 / 307 |
| Unmatched companies | 5 |
| `arr_parse_status = VALID` (ops.article_quality) | 558 |
| `MISSING` / `NOT_AVAILABLE` / `NOT_DISCLOSED` | 66 / 41 / 85 |
| `date_parse_status = VALID` | 750 |
| `date_was_ambiguous` | 106 |
| `category_parse_status = VALID` | 750 |
| `company_match_status` | EXACT 665, ALIAS 63, AMBIGUOUS 3, NOT_IN_METADATA 19 |

---

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| `File is already open ... dbeaver.exe` | Disconnect the DBeaver connection (or close DBeaver), run again |
| `missing sample file` on `seed` | Ensure `Samples/tech_news.csv` and `Samples/company_metadata.json` exist |
| `no CSV files found` | Put a `.csv` in `landing/inbox` or use `run --file` |
| `company metadata` not found | Run `python main.py seed` or pass a valid `metadata_path` |
| PowerShell swallows `$` in a one-liner | Use a `.py` file or a here-string |
| Tests cannot import `src` | Run from the repository root with `python -m pytest` |
| File in `landing/failed` with `row(s) without article_id` | Fill in the `article_id` for the listed rows, then put the corrected file back in `inbox` |
| File in `landing/failed` with `has fewer fields` | Fix the row so it has all 10 columns, then resend |
| `pip install -r requirements.txt` fails on `onnxruntime` | Recreate the venv with Python 3.13 (`py -3.13 -m venv venv`) |
| `export-ai` is slow the first time | The embedding model (about 90 MB) is downloaded once and cached |
