# Assignment Checklist

Last updated: 2026-12-12
Legend: `[x]` done · `[ ]` pending · `[!]` partial / decision needed

---

## Required (non-bonus)

- [x] **`ai_articles_enriched.csv`** with the required columns, written to
  `gold/ai_articles_enriched.csv` by `python main.py export-ai`.
  - Filter (view `gold.v_ai_articles`): `(category = 'AI_ML' OR industry_std = 'AI_ML')`,
    `published_date` 2022-01-01 to 2024-12-31, `arr_usd > 50_000_000`.
  - Columns: `article_id, title, company_name, published_date, category, arr_usd,
    summary, url, industry, founded_year, headquarters, employee_count, is_public,
    stock_ticker, company_age, company_size_category, embedding`.
  - Embedding: all-MiniLM-L6-v2 via fastembed, on `title + summary`.
  - Decision: the OR rule follows the PDF (section 3).
  - Articles of `AMBIGUOUS` companies are included when they match (no company
    row, so company fields are NULL and `company_name` is the raw name).
- [x] **Industry filter:** view `gold.v_arr_observations` exposes `industry` and
  `industry_std` for every valid ARR observation. Example in README.
- [x] **Date, category and ARR threshold filters:** same view (`published_date`,
  `category`, `arr_usd`).
- [x] **One CSV per modeled table:**
  - `bronze/articles_raw.csv`
  - `silver/articles.csv`
  - `ops/article_quality.csv`
  - `ops/article_log.csv`
  - `ops/load.csv`
  - `gold/dim_company.csv`
  - `gold/dim_article.csv`
  - `gold/fact_arr_observation.csv`
  - `ops/unmatched_companies.csv`
  - `gold/ai_articles_enriched.csv` (downstream export)
  - Views (`gold.v_*`) are not materialized and have no CSV by design.
- [x] **Year / quarter / month view:** `gold.v_article_dates`.
- [x] **Data Architecture Document** (`docs/DATA_ARCHITECTURE.md`): complete draft.
  Open items are listed in section 13.
- [x] **README:** rewritten. Covers system requirements (Python 3.13, Windows),
  installation, commands (including `export-ai`), how to regenerate all outputs,
  example queries, outputs, tests and coverage.
- [x] **`requirements.txt`:** `fastembed==0.9.1` (embedding, no PyTorch),
  `numpy==2.5.5` (cosine similarity) and `pytest-cov==7.1.0`.
- [x] **Test coverage measured:** `python -m pytest --cov=src` → 88% total.
  Lowest: `src/cli.py` (64%); `ai_export.py` and `semantic.py` are at 100% with a
  fake embedder (the real model is not loaded in tests).
- [x] **Generated CSVs as deliverables:** copied to `outputs/` and versioned
  with the code. `ai_articles_enriched.csv` at the top, the modeled tables in
  `bronze/`, `silver/`, `gold/`, `ops/`. Refresh steps in README. Regenerated
  from the current code on 2026-12-12.

---

## Reviewer findings

1. [x] **Uncommitted alias change broke 11 tests.** `"The Boring Company /
   SpaceX": "AMBIGUOUS"` restored.
2. [x] **Metadata update breaks Gold.** Silver and gold store a fingerprint of
   `company_metadata.json` and the YAML configs in `ops.build_state`. A change
   forces a full rebuild of that layer.
3. [x] **Valid revenue + invalid date enters fact and views.** The fact requires a
   valid `published_date`.
4. [x] **Samples outside Git but required by code.** `Samples/` is tracked in Git.
5. [x] **Incomplete rows accepted silently.** A row with a blank `article_id`, or
   with fewer fields than the header, rejects the whole file (to `failed/`, row
   numbers in `.error.txt`). See `docs/DATA_ARCHITECTURE.md` 7.4.
6. [x] **Derived-table list wrong on schema change.** `DERIVED_TABLES` named
   `gold.latest_arr_per_company` and `gold.quarterly_arr` (not tables) and omitted
   `gold.dim_company`. Fixed; a test now checks the list against `schema.sql`.
7. [x] **Schema-change migration could fail.** The DDL ran before the old derived
   tables were dropped, so the new views failed against the old tables. Fixed:
   views and derived tables are dropped first, then the DDL runs. A test covers a
   version change that rebuilds `gold.dim_company`.
8. [x] **AI export excluded ambiguous-company articles.** The view joined
   `dim_company` with an inner join. Now it is built on `gold.v_arr_observations`
   (left join). A test covers an ambiguous AI article.
9. [x] **README inconsistent.** Python version, test count, outdated status and
   missing `export-ai` fixed. `docs/RUNNING.md` numbers updated.

---

## Bonus (done)

- [x] Embeddings of `title + summary` (all-MiniLM-L6-v2 via fastembed), in
  `ai_articles_enriched.csv`. Corpus for similarity: all silver articles.
- [x] `find_similar_articles(query_text, top_k=5)` in `src/build/semantic.py`,
  cosine similarity via normalized vectors.
- [x] `top_similar_articles` (top 3, excluding self) as a JSON column in
  `ai_articles_enriched.csv`.
- [x] Hybrid DuckDB search: optional `category`, `industry_std`, `date_from`,
  `date_to` and `min_arr` filters applied over `gold.v_arr_observations` before
  ranking the matching articles by similarity.

---

## Done (non-bonus)

- [x] Bronze ingestion: append-only, file hash, lineage, idempotent.
- [x] Silver: typed/validated, incremental upsert, quality/log tables.
- [x] Gold: dims, ARR fact, unmatched report, incremental updates.
- [x] Revenue/ARR parser (currencies, ranges, multipliers, statuses).
- [x] Date parser (six families, feasibility-first ambiguity policy).
- [x] Category taxonomy (19 → 7, config-driven).
- [x] Company resolution (exact/alias/normalized/fuzzy, ambiguous, unmatched).
- [x] Metadata enrichment (industry, founded year, HQ, employees, public/private,
  ticker, size category, company age).
- [x] Latest/quarterly as on-demand views.
- [x] Incremental processing + `--full` rebuild + schema versioning.
- [x] `ops.load` + `create_key`/`update_key` + `ops.article_log.last_modified`.
- [x] `landing/inbox → processing → archive` lifecycle; invalid files to
  `failed/` with `.error.txt`.
- [x] Archive folders named by UTC run time (`YYYY-MM-DD_HH-MM-SS`).
- [x] Tests: 209 passing.

---

## Next steps

1. Optional: raise coverage in `src/cli.py` (`silver`, `gold`, `info`,
   `export-ai` commands).
2. Optional: store the embeddings in the warehouse so similarity search does not
   recompute them on every call.

---

## Verification

```powershell
python -m pytest -q
python -m pytest --cov=src --cov-report=term-missing
python main.py run
python main.py export-ai
```

Last verified: 2026-12-12 — `python -m pytest -q` → **209 passed**; coverage 88%.

Expected baseline (sample only, fresh bucket):
bronze 750, silver 750, gold 25 companies / 558 observations, latest/quarterly
views 25 / 307, 5 unmatched, AI export 122 articles.
