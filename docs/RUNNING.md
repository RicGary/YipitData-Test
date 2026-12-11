# Running and Testing

Operational runbook for the local pipeline. Commands are PowerShell (Windows);
run them from the repository root.

---

## 1. Setup

```powershell
python -m venv .venv
.\.venv\Scripts\activate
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
| `python main.py run` | Ingests every inbox CSV into bronze, then rebuilds silver |
| `python main.py silver` | Rebuilds `silver.articles` from existing bronze (does not touch the inbox) |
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
file:          tech_news.csv
rows read:     750
rows inserted: 750
rows skipped:  0
export:        D:\Temp\YipitDataBucket\bronze\articles_raw.csv
run id:        ...
silver rows:   750
silver export: D:\Temp\YipitDataBucket\silver\articles.csv
```

Second run is idempotent for bronze:

```
rows read:     750
rows inserted: 0
rows skipped:  750
silver rows:   750
silver export: D:\Temp\YipitDataBucket\silver\articles.csv
```

Rebuild silver only:

```powershell
python main.py silver
```

```
silver rows:   750
silver export: D:\Temp\YipitDataBucket\silver\articles.csv
```

> **DuckDB is single-writer.** Disconnect DBeaver (or any process holding
> `warehouse/tech_news.duckdb`) before running `run`/`silver`; reconnect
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

Current suite: **177 tests**.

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
| `tests/test_cli.py` | `python -m pytest tests/test_cli.py -q` | `init` / `seed` / `run` / `silver` CLI flow |

Single test or single parameter:

```powershell
python -m pytest tests/test_revenue.py::test_full_sample_reconciliation -q
python -m pytest tests/test_dates.py::test_full_sample_dates -q
python -m pytest tests/test_silver.py::test_full_sample_silver -q
```

Tests use temporary buckets (`tmp_path`), so they do not touch
`D:\Temp\YipitDataBucket`.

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

Inspect the artifact: `D:\Temp\YipitDataBucket\silver\articles.csv`.

---

## 5. Inspect with DuckDB / DBeaver

DBeaver setup: **Database → New Database Connection → DuckDB**, URL/path
`D:/Temp/YipitDataBucket/warehouse/tech_news.duckdb`.

Useful queries:

```sql
-- objects
SELECT table_schema, table_name
FROM information_schema.tables
WHERE table_schema IN ('bronze', 'silver', 'gold');

-- bronze row count
SELECT count(*) FROM bronze.articles_raw;

-- silver sample
SELECT article_id, company_name, published_date, category, arr_parse_status, arr_usd
FROM silver.articles
LIMIT 20;

-- reconciliation
SELECT arr_parse_status, count(*) FROM silver.articles GROUP BY 1 ORDER BY 1;
SELECT company_match_status, count(*) FROM silver.articles GROUP BY 1 ORDER BY 1;
SELECT count(*) FROM silver.articles WHERE date_was_ambiguous;
```

If DBeaver is connected, the pipeline cannot write. Disconnect the connection
before `run`/`silver`, then reconnect and refresh (`F5`).

Command-line query (DBeaver disconnected):

```powershell
python -c "import duckdb; c=duckdb.connect('D:/Temp/YipitDataBucket/warehouse/tech_news.duckdb', read_only=True); print(c.execute('select count(*) from silver.articles').fetchone())"
```

---

## 6. Current expected numbers

| Check | Expected |
|---|---|
| Python tests | 177 passed |
| Bronze rows | 750 |
| Silver rows | 750 |
| `arr_parse_status = VALID` | 558 |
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
