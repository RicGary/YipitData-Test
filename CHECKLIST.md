# Assignment Checklist

Last updated: 2026-12-12
Legend: `[x]` done · `[ ]` pending · `[!]` partial / decision needed

---

## Required (non-bonus)

- [x] **`ai_articles_enriched.csv`** with the required columns. Written to
  `gold/ai_articles_enriched.csv` by `python main.py export-ai` (129 rows on the
  real bucket). Embedding: all-MiniLM-L6-v2 via fastembed, on `title + summary`.
  - Filter: `(category = 'AI_ML' OR industry_std = 'AI_ML')`
    AND `published_date` in 2022–2024
    AND `arr_usd > 50_000_000`.
  - Columns: `article_id, title, company_name, published_date, category,
    arr_usd, summary, url, industry, founded_year, headquarters,
    employee_count, is_public, stock_ticker, company_age,
    company_size_category, embedding`.
  - `embedding` is required in the CSV (semantic search itself is bonus).
- [x] **AI filter** as code: view `gold.v_ai_articles` (ARR > $50M, 2022–2024,
  AI by category or industry). Tested with boundary cases.
  - Decision: keep OR, as required by the PDF (section 3). Articles like
    ART0029 (NVIDIA, category DATA_ANALYTICS, industry AI/ML) enter via industry.
  - [x] Export to `ai_articles_enriched.csv` (part 2, with `embedding`).
- [ ] **Industry filter** as function/CLI/view — metadata `industry` is in
  `gold.dim_company`, but there is no convenience filter.
- [x] **One CSV per modeled table.**
  - `bronze/articles_raw.csv`
  - `silver/articles.csv`
  - `ops/article_quality.csv`
  - `ops/article_log.csv`
  - `ops/load.csv`
  - `gold/dim_company.csv`
  - `gold/dim_article.csv`
  - `gold/fact_arr_observation.csv`
  - `ops/unmatched_companies.csv`
  - Views (`gold.v_*`) are not materialized and have no CSV by design.
- [x] **Year / quarter / month view:** `gold.v_article_dates`
  (`article_id`, `published_date`, `published_year`, `published_quarter`,
  `published_month`), derived from `published_date`.
- [x] **Data Architecture Document** (`docs/DATA_ARCHITECTURE.md`): complete draft.
  Covers layers, grain, keys, parsing rules, invalid records, lineage query,
  run/crash behavior, backfills, schema changes and the cloud path. Open items
  in section 13 (incomplete rows, removed articles, parser versioning).
- [!] **README**: has install/run/tests, but still needs system requirements and
  usage/query examples in the README itself (currently in `docs/RUNNING.md`).
- [x] **`requirements.txt` embedding dependency**: `fastembed==0.9.1` (ONNX,
  no PyTorch). Requires Python 3.13: onnxruntime has no wheel for 3.15 yet.
  `numpy` not added (not used).
- [ ] **Test coverage measurement** (`pytest --cov` or equivalent).
- [!] **Generated CSVs as deliverables:** currently in
  `D:\Temp\YipitDataBucket`, outside the repo. Decide whether to copy the
  required outputs into the repository for submission.

---

## Reviewer findings

1. [x] **Uncommitted alias change broke 11 tests.**
   `"The Boring Company / SpaceX": "AMBIGUOUS"` was commented out; restored.
   `python -m pytest -q` is green again.
2. [x] **Metadata update breaks Gold.** Silver and gold now store a
   fingerprint of `company_metadata.json` and the YAML configs in
   `ops.build_state`. A change forces a full rebuild of that layer, so
   `company_age` and match statuses are refreshed. Gold refuses to run if silver
   was built with different reference data (`run` always runs silver first).
   Also: the default metadata path now comes from the bucket passed in, not
   from the environment bucket.
3. [x] **Valid revenue + invalid date enters fact and views.** The fact now
   requires a valid `published_date`. Such observations stay in `silver.articles`
   and `ops.article_quality` (`arr_parse_status=VALID`,
   `date_parse_status=INVALID`) and are not placed in time.
4. [x] **Samples outside Git but required by code.** Removed `/Samples` from
   `.gitignore`; `Samples/` is tracked in Git (PDF, `company_metadata.json`,
   `tech_news.csv`).
5. [x] **Incomplete rows accepted silently.** A row with a blank `article_id`, or
   with fewer fields than the header, now rejects the whole file (to `failed/`,
   with the row numbers in `.error.txt`). See `docs/DATA_ARCHITECTURE.md` 7.4.

---

## Bonus (not required for the non-bonus checklist)

- [ ] Embeddings (`all-MiniLM-L6-v2` or equivalent).
- [ ] `find_similar_articles` + cosine similarity.
- [ ] Hybrid DuckDB search (SQL filters + vector similarity).
- [ ] `top_similar_articles` (top 3, excluding self).

---

## Done (non-bonus)

- [x] Bronze ingestion: append-only, file hash, lineage, idempotent.
- [x] Silver: typed/validated, incremental upsert, quality/log tables.
- [x] Gold: dims, ARR fact, unmatched report, incremental updates.
- [x] Revenue/ARR parser (currencies, ranges, multipliers, statuses).
- [x] Date parser (six families, feasibility-first ambiguity policy).
- [x] Category taxonomy (19 → 7, config-driven).
- [x] Company resolution (exact/alias/normalized/fuzzy, ambiguous, unmatched).
- [x] Metadata enrichment (industry, founded year, HQ, employees,
  public/private, ticker, size category, company age).
- [x] Latest/quarterly as on-demand views.
- [x] Incremental processing + `--full` rebuild + schema versioning.
- [x] `ops.load` + `create_key`/`update_key` + `ops.article_log.last_modified`.
- [x] `landing/inbox → processing → archive` lifecycle; invalid files to
  `failed/` with `.error.txt`.
- [x] Tests: 200 passing.
- [x] Archive folders named by UTC run time (`YYYY-MM-DD_HH-MM-SS`), not a random id.

---

## Next steps

1. Write `docs/DATA_ARCHITECTURE.md`.
2. README final pass (system requirements, usage examples), requirements,
   coverage measurement, CSV deliverables decision.
4. Bonus: semantic search / hybrid / top similar; optional Docker/Airflow/
   dashboard (not required by the PDF).

---

## Verification

```powershell
python -m pytest -q
python main.py run
```

Last verified: 2026-12-12 — `python -m pytest -q` → **200 passed**.
After `python main.py run`, also run `python main.py export-ai` (loads the model).

Expected baseline (sample + current test batches may change totals):
193 tests, bronze/silver 750 sample rows, gold 25 companies / 558 facts,
latest/quarterly views 25 / 307, 5 unmatched.
