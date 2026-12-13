# Acknowledged

**Repository:** [https://github.com/RicGary/YipitData-Test](https://github.com/RicGary/YipitData-Test)

**Submission format:** one PDF. The code and the calculation/result files are
included with the submission; if there is more than one file, they are packed in
a single ZIP (not RAR). No name appears on this document or on the uploaded
files.

**AI use disclaimer:** Acknowledged. AI tools supported the implementation and
the preparation of this document. Every generated change was reviewed, executed
against the sample data, and validated with automated tests before submission.
The approach, the trade-offs, and the results described below can be explained
by the author.

---

# Tech News → ARR Observations

### YipitData Data Engineering Exercise

A local batch pipeline that turns messy technology-news articles into queryable
company ARR observations, with lineage from every modeled value back to the raw
source row.

---

## Executive summary

- **Input:** 750 raw news articles in CSV, with inconsistent currencies, date
  formats, company names, and article categories.
- **Output:** a DuckDB warehouse organized in bronze, silver, gold, and ops
  layers, plus one CSV per modeled table.
- **Scale on the sample:** 750 articles ingested, 25 companies resolved, 558
  valid ARR observations, 122 articles in the required AI export.
- **Reliability:** incremental and idempotent loads, file-level rejection with
  an error report, archive folders named by run time, schema versioning, and
  full lineage.
- **Bonus:** article embeddings, `top_similar_articles` in the AI export,
  semantic search, and hybrid search (SQL filters combined with vector
  similarity).
- **Quality:** 209 automated tests, all passing, 88% line coverage.

---

## 1. What was delivered

| Requirement | Delivery |
|---|---|
| Ingest the raw CSV files | `python main.py run` reads `landing/inbox`, validates each file, and appends rows to bronze with file hash and row lineage. |
| Clean and standardize | Silver parses revenue/ARR, dates, and categories; invalid values are kept with an explicit status instead of being silently dropped. |
| Resolve companies | Exact, alias, normalized, and fuzzy matching, with `AMBIGUOUS` and `UNMATCHED` outcomes recorded in ops. |
| Model ARR observations | Star schema with `dim_company`, `dim_article`, and `fact_arr_observation`. |
| Required AI export | `gold/ai_articles_enriched.csv`, with the assignment filter, metadata enrichment, embeddings, and similar articles. |
| Data architecture document | `docs/DATA_ARCHITECTURE.md`, covering grain, keys, parsing, invalid records, lineage, crash behavior, backfills, schema changes, and a cloud path. |
| Bonus | Similarity search (`find_similar_articles`) and hybrid DuckDB search over the same filters used by the business rules. |

The pipeline is a command-line application. There is no orchestration service:
the assignment asks for a local batch process, and keeping it local makes every
step reproducible and easy to inspect.

---

## 2. Architecture at a glance

```
landing/inbox/*.csv
        |
        v
   +---------+     +---------+     +---------+     +----------------------+
   | bronze  | --> | silver  | --> |  gold   | --> | CSV exports          |
   | raw +   |     | typed + |     | dims +  |     | bronze / silver /    |
   | lineage |     | status  |     | fact +  |     | gold / ops           |
   +---------+     +---------+     | views   |     +----------------------+
        |               |          +---------+
        +---------------+------------------+
                        |
                        v
                 ops: loads, quality, article log, unmatched companies
```

- **Bronze** is append-only. Each row keeps the raw strings, the source file,
  the file hash, and the row number.
- **Silver** holds one typed row per article, with parse and match statuses.
- **Gold** holds the dimensions, the ARR fact, and the views used for analysis.
- **Ops** holds load metadata, quality flags, the article change log, and the
  unmatched-company report.

The warehouse is a single DuckDB file (`warehouse/tech_news.duckdb`). The data
bucket lives outside the repository (`D:\Temp\YipitDataBucket` by default) and
can be moved with the `YIPIT_BUCKET` environment variable, so no generated data
is committed.

### Landing lifecycle

```
landing/inbox/        new CSV files
landing/processing/   file currently being processed (resumed after a crash)
landing/archive/<UTC run time>/   processed files
landing/failed/       rejected files, with a .error.txt explaining why
```

A file is rejected **as a whole** when its header is wrong, a row has extra or
missing fields, or a row has no `article_id`. The error report lists the row
numbers. This protects the warehouse from a partially valid file with a broken
schema. Row-level problems (bad revenue, bad date, unknown category, unmatched
company) do not reject the file: the article is kept and the problem is recorded
as a status.

---

## 3. Data model

### Tables

| Table | Grain | Key |
|---|---|---|
| `bronze.articles_raw` | one source row per file version | `(file_hash, source_row)` |
| `silver.articles` | one article | `article_id` |
| `gold.dim_company` | one resolved company | `company_key` |
| `gold.dim_article` | one article | `article_id` |
| `gold.fact_arr_observation` | one valid ARR observation with a valid date | `article_id` |
| `ops.load` | one loaded file | `load_key` |
| `ops.article_quality` | one article | `article_id` |
| `ops.article_log` | one article | `article_id` |
| `ops.unmatched_companies` | one unresolved name and status | name |

`article_id` is the natural key of an article. `company_key` is a slug of the
company name (for example `amazon-web-services`). The fact stores the ARR value,
the range bounds when the source gives a range, and the company key. An
observation without a valid date is not placed in the fact, because it cannot be
positioned in time; it remains visible in silver and ops.

### Views (computed on demand)

| View | Purpose |
|---|---|
| `gold.v_arr_observations` | One valid ARR observation with article and company context. Used for any filter: date, category, industry, ARR threshold. Keeps ambiguous companies (NULL company fields, raw name fallback). |
| `gold.v_ai_articles` | The AI export filter, built on `v_arr_observations`. |
| `gold.v_latest_arr_per_company` | Most recent ARR observation per company. |
| `gold.v_quarterly_arr` | Quarterly ARR series per company. |
| `gold.v_article_dates` | Date parts derived from `dim_article`. |

Views are intentionally not materialized: they are cheap on this data volume and
always reflect the current tables. If they became hot paths, they could be
materialized without changing the model.

---

## 4. Processing and business rules

### Revenue and ARR

The revenue parser handles:

- multiple currencies, with the configured exchange rates;
- plain values, and ranges (`low - high`, with the range bounds kept);
- multipliers such as `K`, `M`, `B`, and `T`;
- text statuses that are not numbers (for example "undisclosed");
- values below the assignment threshold, kept but excluded from the AI export.

The parser returns a status plus the parsed value, so an invalid value never
becomes a silent zero.

### Dates

The date parser handles six families: ISO dates and timestamps, day-month-name
formats, month-name-day formats, numeric `-` and `/` formats, and date parts
(year, quarter, month). Ambiguity is resolved by feasibility first: `23-08-2023`
must be day-month-year because there is no month 23. When both readings are
possible (`04-05-2021`), the date is marked ambiguous instead of guessed.
Impossible calendar dates are `INVALID`.

### Categories

The source has 19 raw category labels. They are mapped to 7 canonical values
through `config/categories.yml`: `AI_ML`, `DATA_ANALYTICS`, `FINTECH`, `CLOUD`,
`CYBERSECURITY`, `SOFTWARE`, and `SAAS`. The mapping is configuration, not code,
so a new source label can be added without touching the pipeline.

### Companies

Resolution runs in this order:

1. exact match;
2. configured alias;
3. normalized match (case, punctuation, legal suffixes);
4. fuzzy match, accepted only above a string-similarity threshold of 0.92 and
   with a margin of at least 0.05 over the next candidate.

A close call is marked `AMBIGUOUS` rather than forced into a company. A name with
no acceptable match is `UNMATCHED` and appears in
`ops/unmatched_companies.csv`. On the sample, 25 companies are resolved and 5
names remain unmatched.

### Metadata enrichment

Each resolved company receives industry, founded year, headquarters, employee
count, public/private flag, stock ticker, company age, and company size category.
The enrichment is a deterministic join against the provided metadata, with the
fingerprint stored so a metadata change triggers a rebuild of the affected
layers.

---

## 5. Results on the sample

| Metric | Value |
|---|---|
| Raw rows ingested | 750 |
| Articles in silver | 750 |
| Companies resolved | 25 |
| Valid ARR observations in gold | 558 |
| Latest observation per company | 25 |
| Quarterly observations | 307 |
| Unmatched company names | 5 |
| Articles in the AI export | 122 |
| Automated tests | 209 passing |
| Line coverage | 88% |

The 558 observations span 2020-01-10 to 2024-12-26 and range from $5M to
$102.6B. The full range is kept in the fact; the AI export applies its own
threshold.

### Industry composition of the 558 observations

| Industry (`industry_std`) | Observations |
|---|---:|
| DATA_ANALYTICS | 170 |
| CLOUD_COMPUTING | 133 |
| AI_ML | 85 |
| SAAS | 55 |
| CYBERSECURITY | 52 |
| FINTECH | 44 |
| NULL | 19 |

The 19 NULL rows are fully explained: 16 observations come from 4 companies that
are not present in the metadata file, and 3 are articles of companies marked
`AMBIGUOUS` (the detector could not choose between two plausible companies).
They are kept, not dropped.

### AI export rule

`gold/ai_articles_enriched.csv` contains articles that satisfy **all** of:

- **AI:** the article category is `AI_ML` **or** the company industry is
  `AI_ML`;
- **time:** published between 2022-01-01 and 2024-12-31, inclusive;
- **value:** a valid ARR strictly above $50,000,000.

The OR is intentional and follows the assignment wording. An article about a
non-AI topic from a company whose industry is AI/ML still qualifies. On the
sample, NVIDIA enters through the industry rule even though its article category
is not `AI_ML`. Articles of ambiguous companies are included when they match,
with `company_name` falling back to the raw name.

---

## 6. AI export and embeddings

The export has 18 columns: the 16 article/company fields, plus `embedding` and
`top_similar_articles`.

- **Embedding model:** `sentence-transformers/all-MiniLM-L6-v2`, run through
  `fastembed` (ONNX runtime, no PyTorch).
- **Text embedded:** `title + summary`.
- **Vector:** 384 floats, normalized to length 1, stored as JSON.
- **Similarity corpus:** all 750 silver articles, not only the 122 AI articles.
  This makes "similar article" mean similar to anything in the news set.
- **`top_similar_articles`:** the three most similar other articles by cosine
  similarity, best first, as a JSON list of ids. An article is never its own
  neighbour.

Because the vectors are normalized, cosine similarity is a dot product, which
keeps the ranking code small and fast.

### Sanity check on real results

For the article "Confluent Reports Record Revenue Growth", the three neighbours
are other Confluent articles (European expansion, regulatory scrutiny, and a new
AI-powered product), which is the expected behavior.

One data observation, not a bug: some titles appear in several distinct articles
with different ids, dates, and ARR values. "MongoDB Expands into European
Market", for example, appears five times in the sample. Similarity search can
return those as neighbours because they are different articles.

---

## 7. Bonus: semantic and hybrid search

### Semantic search

```python
from src.build.semantic import find_similar_articles

find_similar_articles("AI chip shortage", top_k=5)
# [('ART0123', 0.61), ('ART0457', 0.58), ...]  # (article_id, cosine score)
```

### Hybrid search (SQL filters + similarity)

The same function accepts optional filters. They run first in DuckDB over
`gold.v_arr_observations`; only the matching articles are embedded and ranked.
This combines business filtering with semantic ranking:

```python
find_similar_articles(
    "record revenue growth cloud data platform",
    top_k=5,
    category="AI_ML",                 # article category
    industry_std="CLOUD_COMPUTING",   # company industry (independent filter)
    date_from="2023-06-01",
    date_to="2024-12-31",
    min_arr=1_000_000_000,            # inclusive
)
```

On the real sample, that query produces 40 candidates and returns:

| Rank | Article | Title | Score |
|---:|---|---|---:|
| 1 | ART0563 | CloudFlare Reports Record Revenue Growth | 0.612 |
| 2 | ART0522 | Azure Reports Record Revenue Growth | 0.571 |
| 3 | ART0638 | Databricks Partners with Major Enterprise Client | 0.450 |
| 4 | ART0740 | Tesla Achieves Profitability Milestone | 0.326 |
| 5 | ART0610 | Cloudflare Releases Open Source Framework | 0.325 |

Every returned article was checked against the filters in SQL: category
`AI_ML`, date on or after 2023-06-01, and ARR of at least $1B. Without the
filters the ranking changes, which confirms that filtering happens before the
similarity ranking.

The embeddings are computed at call time and are not persisted in the warehouse;
the AI export is the only persisted copy. This is a deliberate simplicity
trade-off, documented below.

---

## 8. Reliability and operations

- **Idempotency:** re-running the pipeline does not duplicate data. Bronze keys
  are `(file_hash, source_row)`, the file hash is unique in `ops.load`, and
  silver/gold upsert by `article_id`.
- **Incremental processing:** only new or changed articles and companies are
  rebuilt. `run --full` rebuilds silver and gold from bronze after a parsing or
  configuration change.
- **Reference fingerprint:** the metadata and config fingerprint is stored with
  each layer. If it changes, the dependent layer is rebuilt automatically.
- **Crash safety:** the file stays in `processing/` until silver and gold are
  committed. A rerun skips already-written bronze rows and catches up the rest.
  CSV exports are written to a temporary file and then atomically replaced.
- **Schema versioning:** the warehouse stores a schema version (currently 5).
  On a version change, the pipeline drops dependent views and derived tables
  before applying the new DDL, which avoids DuckDB's dependency errors.
- **Lineage:** every fact article can be traced to its silver row, to the
  `ops.article_log` entry, to the `ops.load` record, and finally to the source
  file and row number.
- **Same clock for archive and load:** the archive folder name and
  `ops.load.ingested_at` both use the UTC run start time, so a folder can be
  matched to its load.

---

## 9. How to reproduce

Requirements: Windows 10/11, PowerShell, Python 3.13, and internet access on the
first `export-ai` (to download the ~90 MB embedding model).

```powershell
py -3.13 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt

python main.py init          # bucket folders + DuckDB schemas
python main.py seed          # sample CSV and metadata into the bucket
python main.py run           # ingest, then incremental silver and gold
python main.py export-ai     # AI CSV with embeddings and similar articles
```

Rebuild everything after a code or config change:

```powershell
python main.py run --full
python main.py export-ai
```

The required result files are copied to `outputs/`:

```
outputs/ai_articles_enriched.csv
outputs/bronze/articles_raw.csv
outputs/silver/articles.csv
outputs/gold/dim_company.csv
outputs/gold/dim_article.csv
outputs/gold/fact_arr_observation.csv
outputs/ops/article_quality.csv
outputs/ops/article_log.csv
outputs/ops/load.csv
outputs/ops/unmatched_companies.csv
```

Views are computed on demand and therefore have no CSV.

---

## 10. Validation

### Automated tests

```powershell
python -m pytest -q
python -m pytest --cov=src --cov-report=term-missing
```

Result on the final code: **209 passed**, **88%** line coverage. The embedding
modules are tested with a deterministic fake embedder, so tests are fast and do
not download the model. `src/build/ai_export.py` and `src/build/semantic.py`
are at 100% coverage. The lowest module is `src/cli.py` at 64%, where the
`silver`, `gold`, `info`, and `export-ai` commands are not exercised.

Tests use temporary buckets and never touch the real data directory. They cover,
among other things:

- the revenue and date parsers, including ambiguous and impossible dates;
- category mapping and company resolution, including ambiguous and unmatched
  names;
- bronze/silver/gold builds, incremental upserts, and `--full` rebuilds;
- invalid files moving to `failed/` with an error report;
- the AI export columns, filter, embeddings, and top-similar neighbours;
- semantic search ranking and hybrid filters;
- schema migration order and the reference fingerprint.

### Manual checks on the real sample

- Rebuilt the warehouse from the sample and compared row counts at every layer
  (750 / 750 / 25 / 558 / 122).
- Checked the AI export: 122 rows, 18 columns, 384-dimension embeddings, no
  self-neighbour, and no article outside 2022-2024 or at or below $50M.
- Ran the hybrid query above and verified every returned row against the SQL
  filters.
- Checked lineage from a fact row back to the source file and row number.

---

## 11. Trade-offs and limitations

- **Embeddings are recomputed per search call.** Persisting them in DuckDB
  would make `find_similar_articles` faster. It was left out to keep the
  warehouse simple; the AI CSV is the persisted copy.
- **No orchestration (Airflow/Docker).** The assignment asks for a local batch
  process. `docs/DATA_ARCHITECTURE.md` describes how the same layers would run in
  the cloud, but adding orchestration now would add surface area without
  improving the required result.
- **File-level rejection is strict.** A single malformed row (extra/missing
  fields or no `article_id`) rejects the whole file. This is safer than
  partially loading a file with a broken schema, but it means the operator must
  fix and resubmit the file.
- **Ambiguous companies are not guessed.** They are flagged and kept with the
  raw name, which preserves the observation without inventing a link.
- **Unmatched names are reported, not dropped.** Five names on the sample are in
  `ops/unmatched_companies.csv` for follow-up.
- **The sample data itself has duplicates by title.** They are different
  articles with different ids, dates, and values, so they are kept and
  documented.

---

## 12. Repository map

```
src/
  cli.py                 commands: init, seed, run, silver, gold, export-ai, info
  config.py              bucket paths and configuration loading
  build/
    bronze.py            raw ingestion, lineage, file validation
    silver.py            typed articles, incremental upsert
    gold.py              dimensions, ARR fact, views, exports
    embeddings.py        all-MiniLM-L6-v2 via fastembed
    semantic.py          cosine similarity and hybrid search
    ai_export.py         AI CSV with embedding and top_similar_articles
    reference.py         metadata/config fingerprint
  parsing/               revenue, dates, categories
  resolution/            company matching
  db/
    connection.py        DuckDB connection and schema versioning
    schema.sql           tables and views
config/                  currencies, categories, company aliases
Samples/                 sample CSV, metadata, assignment PDF
tests/                   automated test suite
docs/
  DATA_ARCHITECTURE.md   data architecture and operational rules
  RUNNING.md             runbook, checks, and expected numbers
outputs/                 required CSV copies (not committed)
CHECKLIST.md             implementation and review tracker
SUBMISSION.md            this document
main.py                  CLI entry point
requirements.txt         pinned dependencies
```

Documentation included with the code:

- `docs/DATA_ARCHITECTURE.md`: grain, keys, parsing rules, invalid records,
  lineage, run/crash behavior, backfills, schema changes, and cloud path.
- `docs/RUNNING.md`: runbook, per-module checks, DBeaver queries, and expected
  numbers.
- `CHECKLIST.md`: requirement coverage and reviewer findings.

---

## 13. Closing note

The implementation favors explicit rules and observable state over hidden
cleverness: every rejected row, unmatched company, ambiguous name, and invalid
value has a status or a report entry. The result is a small pipeline that can be
rebuilt from raw files, audited back to the source, and extended without
rewriting the model. The bonus search reuses the same warehouse filters, so
semantic ranking and business rules do not diverge.
