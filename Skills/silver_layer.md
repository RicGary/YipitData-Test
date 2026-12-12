# Skill: Silver Layer — Typed Articles

**Scope:** turn new/changed bronze articles into typed, validated rows in
`silver.articles`, with parse/matching statuses and lineage. No aggregation
happens here.

---

## 1. Flow

```
bronze.articles_raw
   │  new or newer articles (incremental; or all on --full)
   ▼
silver.articles          (DuckDB table, upsert by article_id)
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

`silver.articles` keeps only core values and row-level lineage:

| Group | Columns |
|---|---|
| Article | `article_id`, `title`, `summary`, `url`, `author`, `word_count` |
| Company | `company_name_raw`, `company_name` (canonical) |
| Date | `published_date_raw`, `published_date` |
| Category | `category_raw`, `category` |
| Revenue | `revenue_raw`, `arr_usd`, `currency`, `fx_rate`, `is_range`, `range_low_usd`, `range_high_usd` |
| Lineage | `create_key`, `update_key` |

`published_year`, `published_quarter` and `published_month` are **not stored**;
derive them from `published_date` (`EXTRACT`/`DATE_TRUNC`) or use a date view.

Statuses, scores and flags live in `ops.article_quality` (one row per article):

| Column | Meaning |
|---|---|
| `arr_parse_status` | revenue status (`VALID`, `MISSING`, `NOT_AVAILABLE`, `NOT_DISCLOSED`, `PARSE_ERROR`) |
| `date_parse_status` | date status (`VALID`, `MISSING`, `INVALID`) |
| `date_was_ambiguous` | numeric date ambiguity flag |
| `date_format` | detected source format |
| `category_parse_status` | `VALID`, `MISSING`, `UNKNOWN` |
| `company_match_status` | `EXACT`, `ALIAS`, `FUZZY`, `AMBIGUOUS`, `NOT_IN_METADATA`, `MISSING` |
| `company_match_score` | 1.0 or fuzzy ratio |
| `company_is_in_metadata` | whether the company came from metadata |

`ops.article_log` is the compact per-article lineage/recency log:

| Column | Meaning |
|---|---|
| `article_id` | article key |
| `create_key` | load that first created the article |
| `update_key` | last load that changed it (`0` = never updated) |
| `last_modified` | `ops.load.ingested_at` of the effective load key |

`ops.load` stores load-level lineage once per file: `load_key`, `source_file`,
`file_hash`, `ingested_at`, `run_id`, `pipeline_version`. In `silver.articles`:

- `create_key` = load that first created the article;
- `update_key` = last load that changed it (`0` when never updated);
- exact source-row lookup uses the effective load key + `article_id` in bronze.

Non-valid rows are kept. Only `arr_parse_status = 'VALID'` (quality) produces an
`arr_usd`; the gold fact uses that filter.

`word_count` is cast to `INTEGER`; invalid/empty becomes `NULL` (the raw value
stays in bronze). Metadata enrichment (industry, founded year, HQ, size, etc.)
is **not** copied here; it belongs to `gold.dim_company`.

---

## 4. Build behavior

1. `init_schemas` ensures the tables exist (and upgrades derived tables when
   `ops.schema_version` changes).
2. `ops_ensure_loads` backfills `ops.load` for bronze files without a load row.
3. Select bronze articles whose effective load key is newer than silver
   (`silver_changed_bronze_articles`); with `--full`, select all latest bronze
   rows.
4. For each row: `parse_revenue`, `parse_date`, `parse_category`,
   `CompanyResolver.resolve`.
5. Incremental upsert inside a transaction:
   - stage the changed `article_id`s in a temporary table;
   - delete only those article_ids from silver and quality;
   - insert the new silver + quality rows and refresh `ops.article_log`;
     `COMMIT` (rollback on failure).
   `--full` deletes all silver + quality + log then inserts all.
6. Export `silver/articles.csv` atomically (temp file + `os.replace`).

Incremental is the default. A full rebuild is opt-in for parser/config/logic
changes. At 750 rows both are fast; the incremental path is what maps to
partition overwrite/`MERGE` at scale.

---

## 5. Runbook

```powershell
python main.py run
```

or, to update silver without touching the inbox:

```powershell
python main.py silver
```

Force a full rebuild after a parser/config change:

```powershell
python main.py silver --full
```

Expected output:

```
rows read:     750
rows inserted: 0        # second run
rows skipped:  750
silver rows:    750
silver changed: 0
silver export:  D:\Temp\YipitDataBucket\silver\articles.csv
```

> DuckDB is single-writer. Disconnect DBeaver (or any process holding
> `warehouse/tech_news.duckdb`) before running; reconnect afterwards.

Also exported by this layer: `ops/article_quality.csv`,
`ops/article_log.csv` and `ops/load.csv`.

Inspect in DBeaver:

```sql
SELECT * FROM silver.articles LIMIT 100;
```

---

## 6. Code map

| File | Responsibility |
|---|---|
| `src/build/silver.py` | `build_silver`, changed-article selection, scoped upsert |
| `src/build/queries_helpers.py` | `QUERIES` mapping (changed/delete/insert/quality SQL) |
| `src/db/schema.sql` | `silver.articles`, `ops.article_quality`, `ops.article_log`, `ops.load` DDL |
| `src/db/connection.py` | `export_table` (shared with bronze) |
| `src/cli.py` | `run` = bronze ingest + incremental silver/gold |
| `tests/test_silver.py` | typed/flags, ranges, incremental update, idempotency, full sample |

---

## 7. Test evidence

- 189 tests pass (`python -m pytest`).
- Full sample (750):
  - `arr_parse_status`: `VALID` 558, `MISSING` 66, `NOT_AVAILABLE` 41,
    `NOT_DISCLOSED` 85.
  - `date_parse_status`: `VALID` 750; `date_was_ambiguous` 106.
  - `category_parse_status`: `VALID` 750.
  - `company_match_status`: `EXACT` 665, `ALIAS` 63, `AMBIGUOUS` 3,
    `NOT_IN_METADATA` 19.
  - Incremental test: a corrected article + a new article -> `changed=2`,
    total 3; a second run -> `changed=0`.
  - `ops.article_log`: 750 rows; `ART0001` create=1/update=0; corrected
    `ART9001`-style flow preserves create and sets update to the new load.
  - Golden: `ART0002 → 310,000,000`, `ART0007 → 75,000,000,000`,
    `ART0021 → 2,400,000,000`, `ART0698` range, `ART0715` company `NULL`,
    `ART0749 → SpaceX` (xAI).
- Re-running `build_silver` keeps exactly 750 rows.

---

## 8. Next step

Gold is implemented — see `Skills/gold_layer.md`. Next: semantic search / AI
export (`embedding`, `top_similar_articles`, `ai_articles_enriched.csv`).

---

## 9. Anti-patterns

- Deduping in bronze instead of silver.
- Dropping non-valid revenue/date/category rows instead of flagging them.
- Aggregating in silver.
- Joining company metadata into every article row (belongs to the dimension).
- Copying the raw article into gold without lineage.
- Running the pipeline while DBeaver holds the DuckDB file.
