# Skill: Gold Layer — Analytical Model

**Scope:** turn `silver.articles` into the analytical star-ish model: company and
article dimensions, the ARR fact, on-demand latest/quarterly views and the
unmatched report. No parsing happens here; gold is SQL + a small Python
company-dim build.

---

## 1. Flow

```
silver.articles
   │
   ├─ dim_company  (metadata + external companies)
   ├─ dim_article  (article attributes + company_key + company_age)
   ├─ fact_arr_observation (valid ARR only)
   ├─ v_latest_arr_per_company  (view, on demand)
   ├─ v_quarterly_arr           (view, on demand)
   └─ ops.unmatched_companies
        │
        ▼
gold/*.csv + ops/unmatched_companies.csv
```

`python main.py gold` builds incrementally by default; `python main.py gold
--full` rebuilds everything. `python main.py run` does bronze + silver + gold.

### Incremental behavior

1. `dim_company` is small and refreshed fully.
2. `_changed_gold_articles` = silver articles new or newer than
   `gold.dim_article` (by effective load key `create_key`/`update_key`).
3. Only changed article_ids are replaced in `dim_article` and `fact`.
4. Latest/quarterly are views, so there is nothing to refresh; they always read
   the current fact.
5. The unmatched report is small and refreshed fully.

A full rebuild is opt-in for logic/config changes (alias, taxonomy, rates).
At scale this maps to `MERGE` by `article_id` and partition overwrite for facts.

---

## 2. Table catalog

| Object | Grain | Key |
|---|---|---|
| `gold.dim_company` | one per resolved company (metadata + external) | `company_key` |
| `gold.dim_article` | one per article | `article_id` |
| `gold.fact_arr_observation` | one per valid ARR observation | `article_id` |
| `gold.v_latest_arr_per_company` | **view**, one per company (on demand) | `company_key` |
| `gold.v_quarterly_arr` | **view**, one per company × quarter (on demand) | (`company_key`, `quarter_start`) |
| `gold.v_article_dates` | **view**, article date parts (on demand) | `article_id` |
| `ops.unmatched_companies` | one per unresolved raw name | (`company_name_raw`, `match_status`) |

`company_key` is a slug: `openai`, `spacex`, `amazon-web-services`,
`mistral-ai`.

---

## 3. Company dimension

- All 21 metadata companies are included, even if an article is missing.
- Companies absent from metadata (`Cohere`, `Mistral AI`, `Perplexity AI`,
  `Hugging Face`) get rows with `is_in_metadata=false` and NULL metadata fields,
  so their ARR observations stay queryable.
- `company_size_category`: `< 10,000` Small; `10,000–30,000` Medium; `> 30,000`
  Large.
- `metadata_issues` is a `;`-separated string (`PRIVATE_WITH_TICKER`,
  `PUBLIC_WITHOUT_TICKER`); the source metadata is never rewritten.
- `industry_std` normalizes `AI/ML` → `AI_ML` (used by the AI filter later).
- `The Boring Company / SpaceX` is `AMBIGUOUS` and gets **no** company row.

Current count: 25 (21 metadata + 4 external).

---

## 4. Article dimension

- One row per article, including ambiguous companies.
- `company_key` is NULL when the company is not safely resolved (the 3
  `The Boring Company / SpaceX` rows).
- `company_age = year(published_date) - founded_year` when valid; NULL for
  external companies or negative ages.
- `company_size_category` stays in `dim_company`; it is a company attribute.
- Stores only `published_date`; year/quarter/month are derived in queries.
- Parse/match statuses live in `ops.article_quality`.
- Lineage is `create_key`/`update_key` (to `ops.load`). Exact source-row lookup
  uses the load key + `article_id` in bronze.

## 5. ARR fact

- Only `arr_parse_status = 'VALID'`; 558 rows.
- All valid observations are kept, including the 3 ambiguous ones with
  `company_key = NULL`. Nothing is silently dropped; company-level marts
  exclude NULL keys. Ambiguity is visible in `ops.article_quality`.
- `as_of_date` is the article `published_date`.
- Carries the measure/range (`arr_usd`, `is_range`, range ends) and lineage
  (`create_key`, `update_key`). `revenue_raw`, `currency` and `fx_rate` are
  audited through `silver.articles` by `article_id`; they are not duplicated.
- No status columns, no date parts and no `source_row` are duplicated here.

## 6. Latest and quarterly (views)

- `gold.v_latest_arr_per_company`: view, one row per company with a resolved
  key; latest by `as_of_date DESC, effective load key DESC, article_id DESC`
  (`COALESCE(NULLIF(update_key,0), create_key)`).
- `gold.v_quarterly_arr`: view, one row per company × calendar quarter; last
  observation in the quarter with the same tie-break. `quarter_start` is the
  first day of the quarter (`date_trunc('quarter', …)::DATE`).
- Views are computed on demand; they are not materialized, refreshed or
  exported. If a consumer needs them frequently, a materialized snapshot can be
  added later.
- Companies/quarters with no valid observation do not appear.
- Ambiguous rows (NULL key) are excluded from both.

---

## 7. Unmatched report

`ops.unmatched_companies` groups silver rows with `NOT_IN_METADATA` or
`AMBIGUOUS`:

- raw name, match status, article count, comma-separated article IDs,
  first/last published date.
- Current: Cohere 8, Mistral AI 5, Perplexity AI 3, Hugging Face 3,
  The Boring Company / SpaceX 3.

---

## 8. Code map

| File | Responsibility |
|---|---|
| `src/build/gold.py` | `build_gold`, company-dim rows, incremental/scoped updates, exports |
| `src/build/queries_helpers.py` | all gold/ops SQL in `QUERIES` |
| `src/db/schema.sql` | gold/ops DDL, `ops.load` and `ops.article_quality` |
| `src/cli.py` | `gold`/`gold --full`; `run` calls bronze + silver + gold |
| `tests/test_gold.py` | dims, fact, views, unmatched, incremental update, idempotency, full sample |

---

## 9. Runbook

```powershell
# incremental pipeline
python main.py run

# or gold only, from existing silver
python main.py gold

# full rebuild (after a logic/config change)
python main.py gold --full
```

Expected:

```
gold dim_company:  25
gold dim_article:  750
gold fact_arr:     558
gold unmatched:    5
gold changed:      0
gold export dir:   D:\Temp\YipitDataBucket\gold
```

> DuckDB is single-writer. Disconnect DBeaver before running.

---

## 10. Test evidence

- 189 tests pass.
- Full sample:
  - `dim_company` 25, `dim_article` 750
  - `fact_arr_observation` 558 (3 NULL company keys)
  - `v_latest_arr_per_company` 25, `v_quarterly_arr` 307 (views)
  - `ops.unmatched_companies` 5
  - SpaceX: `is_in_metadata=true`, industry `AI/ML`, size `Large`
  - Cohere: `is_in_metadata=false`, metadata NULL
  - `ART0001` company_age 17; `ART0715` company_age NULL
  - `ART0002` fact: `datarobot`, 2023-02-23, $310M
- Rebuilding gold twice keeps the same counts (`changed=0` on the second run).
- Incremental test: one new SpaceX article -> `changed=1`, fact 559,
  latest view updated to the new date; unchanged companies keep their rows.
- `--full` produces the same final counts as the initial build.

---

## 11. Next step

Semantic search:

- embeddings for title + summary (`all-MiniLM-L6-v2` or equivalent);
- `gold_article_embeddings` + persisted artifacts;
- cosine search + hybrid SQL;
- `top_similar_articles`;
- `ai_articles_enriched.csv` with `embedding` and the AI filter
  (`category = 'AI_ML' OR industry_std = 'AI_ML'`, 2022–2024, `arr_usd > 50M`).

Then the Data Architecture Document, Airflow + Docker, optional dashboard.

---

## 12. Anti-patterns

- Dropping ambiguous/valid observations instead of keeping them with a flag.
- Attributing ambiguous names to a company.
- Putting `company_age`/size in the wrong grain.
- Joining `fact` to `silver` at query time instead of using the modeled dims.
- Rebuilding silver inside `gold`; layers stay separate.
- Writing gold CSVs without atomic replace.
