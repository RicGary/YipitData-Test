# Skill: Silver Layer — Typed Articles

**Scope:** turn the latest bronze row of each article into one typed, validated
row in `silver.articles`, with parse/matching statuses and lineage. No
aggregation happens here.

---

## 1. Flow

```
bronze.articles_raw
   │  latest version per article_id
   ▼
silver.articles          (DuckDB table, full refresh)
   │
   ▼
silver/articles.csv      (published artifact)
```

Inputs: bronze table + `reference/company_metadata.json` +
`config/company_aliases.yml` (through the resolver).

---

## 2. Grain and dedupe

- Grain: **one row per `article_id`**.
- Bronze keeps every file version. Silver picks the latest:
  `ROW_NUMBER() OVER (PARTITION BY article_id ORDER BY ingested_at DESC,
  source_row DESC)` and keeps `rn = 1`.
- A corrected article in a new file wins; the old bronze row remains for audit.
- `article_id` is the primary key. No `article_seq`/surrogate (Option A).

---

## 3. Columns

Parsed values sit next to raw values and statuses:

| Group | Columns |
|---|---|
| Article | `article_id`, `title`, `summary`, `url`, `author`, `word_count` |
| Company | `company_name_raw`, `company_name`, `company_match_status`, `company_match_score`, `company_is_in_metadata` |
| Date | `published_date_raw`, `published_date`, `published_year`, `published_quarter`, `published_month`, `date_parse_status`, `date_was_ambiguous`, `date_format` |
| Category | `category_raw`, `category`, `category_parse_status` |
| Revenue | `revenue_raw`, `arr_parse_status`, `arr_usd`, `currency`, `fx_rate`, `is_range`, `range_low_usd`, `range_high_usd` |
| Lineage | `source_file`, `file_hash`, `source_row`, `ingested_at`, `run_id`, `pipeline_version` |

Status vocabularies come from the parsers:

- revenue: `VALID`, `MISSING`, `NOT_AVAILABLE`, `NOT_DISCLOSED`,
  `PARSE_ERROR`;
- date: `VALID`, `MISSING`, `INVALID`;
- category: `VALID`, `MISSING`, `UNKNOWN`;
- company: `EXACT`, `ALIAS`, `FUZZY`, `AMBIGUOUS`, `NOT_IN_METADATA`,
  `MISSING`.

Non-valid rows are kept. Only `arr_parse_status = 'VALID'` produces an
`arr_usd`; the gold fact will use that filter.

`word_count` is cast to `INTEGER`; invalid/empty becomes `NULL` (the raw value
stays in bronze). Metadata enrichment (industry, founded year, HQ, size, etc.)
is **not** copied here; it belongs to `gold.dim_company`.

---

## 4. Build behavior

1. `init_schemas` ensures the tables exist.
2. Read the latest bronze version per article.
3. For each row: `parse_revenue`, `parse_date`, `parse_category`,
   `CompanyResolver.resolve`.
4. Full refresh inside a transaction:
   `DELETE FROM silver.articles` + `executemany(INSERT)` + `COMMIT`
   (rollback on failure).
5. Export `silver/articles.csv` atomically (temp file + `os.replace`).

At 750 rows a full refresh is cheaper and simpler than a merge; the merge path
is documented for scale.

---

## 5. Runbook

```powershell
python main.py run
```

or, to rebuild silver without touching the inbox:

```powershell
python main.py silver
```

Expected output:

```
rows read:     750
rows inserted: 0        # second run
rows skipped:  750
silver rows:   750
silver export: D:\Temp\YipitDataBucket\silver\articles.csv
```

> DuckDB is single-writer. Disconnect DBeaver (or any process holding
> `warehouse/tech_news.duckdb`) before running; reconnect afterwards.

Inspect in DBeaver:

```sql
SELECT * FROM silver.articles LIMIT 100;
```

---

## 6. Code map

| File | Responsibility |
|---|---|
| `src/build/silver.py` | `build_silver`, latest-version dedupe, full refresh |
| `src/build/queries_helpers.py` | `QUERIES` mapping (latest/delete/insert SQL) |
| `src/db/schema.sql` | `silver.articles` DDL |
| `src/db/connection.py` | `export_table` (shared with bronze) |
| `src/cli.py` | `run` = bronze ingest + silver build |
| `tests/test_silver.py` | typed/flags, ranges, idempotency, full sample |

---

## 7. Test evidence

- 177 tests pass (`python -m pytest`).
- Full sample (750):
  - `arr_parse_status`: `VALID` 558, `MISSING` 66, `NOT_AVAILABLE` 41,
    `NOT_DISCLOSED` 85.
  - `date_parse_status`: `VALID` 750; `date_was_ambiguous` 106.
  - `category_parse_status`: `VALID` 750.
  - `company_match_status`: `EXACT` 665, `ALIAS` 63, `AMBIGUOUS` 3,
    `NOT_IN_METADATA` 19.
  - Golden: `ART0002 → 310,000,000`, `ART0007 → 75,000,000,000`,
    `ART0021 → 2,400,000,000`, `ART0698` range, `ART0715` company `NULL`,
    `ART0749 → SpaceX` (xAI).
- Re-running `build_silver` keeps exactly 750 rows.

---

## 8. Next step

Gold:

- `dim_company` (metadata + `is_in_metadata=false` for unmatched);
- `dim_article`;
- `fact_arr_observation` (only `arr_parse_status='VALID'`);
- `latest_arr_per_company`, `quarterly_arr`;
- unmatched report;
- one CSV per modeled table.

---

## 9. Anti-patterns

- Deduping in bronze instead of silver.
- Dropping non-valid revenue/date/category rows instead of flagging them.
- Aggregating in silver.
- Joining company metadata into every article row (belongs to the dimension).
- Copying the raw article into gold without lineage.
- Running the pipeline while DBeaver holds the DuckDB file.
