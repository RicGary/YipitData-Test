# Skill: Project Skaffold — Tech News → ARR Pipeline

**Use this skill** for any task in this repository: scaffolding, parsers, layer
builders, tests, Airflow, Docker, semantic search or documentation. It captures the
conventions and decisions made so far so that new work stays consistent.

---

## 1. Non-negotiables (read first)

1. **Create only what is used now.** No placeholder packages, empty `__init__.py`,
   stub modules, unused config files, unused dependencies or speculative folders.
   If a file is not imported/executed by the current increment, it does not exist.
2. **Work in small increments.** One module + its tests per step. Run the tests
   before moving on.
3. **Run from the repository root.** `python main.py ...` and `python -m pytest`
   must work without installing the project.
4. **Generated data never goes inside the repository.** It lives in the bucket
   (`YIPIT_BUCKET`, default `D:\Temp\YipitDataBucket`).
5. **No silent data loss.** Invalid/missing values are kept visible with a status
   and counted; they are excluded from facts, not deleted from the model.
6. **Do not rewrite source values.** Validation flags anomalies; it does not
   "correct" the metadata or the raw revenue string.
7. **Tests are part of the increment.** A parser or builder without tests is not
   done.
8. **Keep `README.md` truthful.** Update commands/layout when behavior changes.
9. **Do not edit `Obsidian/.../Thought Processing.md` unless explicitly asked.**

---

## 2. Repository contract

Current layout (follow it; add folders only when they contain real code):

```
.
├─ src/
│  ├─ config.py          # Bucket + bucket_paths + load_yaml
│  ├─ cli.py             # init / seed / run / silver / info
│  ├─ build/
│  │  ├─ bronze.py       # raw ingestion + CSV export
│  │  ├─ silver.py       # typed articles + full refresh
│  │  └─ queries_helpers.py  # QUERIES mapping (build SQL)
│  ├─ parsing/
│  │  ├─ revenue.py      # revenue/ARR normalization
│  │  ├─ dates.py        # date normalization + ambiguity flags
│  │  ├─ categories.py   # 19 raw labels -> 7 canonical values
│  │  └─ parsing_config.py  # shared statuses, months, grammar
│  ├─ resolution/
│  │  └─ company_matcher.py  # alias, normalized and fuzzy company matching
│  └─ db/
│     ├─ connection.py   # DuckDB connect / schema init
│     └─ schema.sql      # schemas + tables (bronze/silver)
├─ config/
│  ├─ currencies.yml     # currency symbols + multiply/divide factors
│  ├─ categories.yml     # category taxonomy
│  └─ company_aliases.yml  # raw names -> canonical / AMBIGUOUS
├─ tests/
│  ├─ test_bronze.py
│  ├─ test_cli.py
│  ├─ test_config.py
│  ├─ test_db.py
│  ├─ test_revenue.py
│  ├─ test_dates.py
│  ├─ test_categories.py
│  ├─ test_company_matcher.py
│  └─ test_silver.py
├─ docs/
│  └─ RUNNING.md        # runbook: commands, tests, manual checks
├─ main.py               # entry point
├─ requirements.txt
├─ .gitignore
├─ README.md
└─ Skills/
   ├─ skaffold.md        # umbrella skill
   ├─ bronze_layer.md    # stage skill
   ├─ parsing.md         # stage skill (revenue, dates, categories)
   ├─ company_resolution.md  # stage skill
   └─ silver_layer.md    # stage skill
```

Conventions:

- **`src/` is the source root.** Imports are `from src.config import ...`,
  `from src.db.connection import ...`.
- **No `__init__.py`.** Python 3 namespace packages make them unnecessary here.
  Do not add them unless the project is packaged/installed (then add packaging
  config at the same time).
- **No `__main__.py`.** `main.py` at the root is the entry point.
- **No `pyproject.toml`** while this is a plain app. Add it only if packaging,
  installing or pytest configuration becomes necessary.
- **One `requirements.txt`.** Test dependencies live there too, under a comment.
  No `requirements-dev.txt`.
- **No `dataclass`/`classmethod`/`property` decoration for simple config.**
  A plain class or function is preferred. Use decorators only when they remove
  real complexity.
- **Standard library + `duckdb`.** Do not add pandas/polars/pydantic unless a
  concrete requirement forces it.
- **`pathlib` for paths.** No string concatenation of paths.
- **snake_case**, short docstrings, pure functions where possible.
- **SQL:** DDL lives in `src/db/schema.sql`. Build statements live in
  `src/build/queries_helpers.py` as a `QUERIES` dict (name → SQL). Dynamic
  helpers such as `export_table` stay in `src/db/connection.py`.
- **Config holds data, not behavior.** Rates, symbols, aliases, taxonomy and
  thresholds belong in `config/`. Statuses, regex and parsing rules live in
  `src/parsing/parsing_config.py` or the parser module.
- **Parsing vs resolution.** `src/parsing/` is pure field normalization.
  `src/resolution/` matches entities against reference data (metadata, aliases,
  fuzzy score, ambiguity). Do not merge them.

Commands:

```powershell
python main.py init    # bucket folders + DuckDB schemas
python main.py seed    # copy Samples into the bucket
python main.py info    # paths, schemas, inbox contents
python -m pytest       # tests
```

---

## 3. Bucket contract

Root: `YIPIT_BUCKET` env var, default `D:\Temp\YipitDataBucket`.

```
bucket/
├─ landing/inbox/      # new CSV batches
├─ reference/          # company_metadata.json
├─ bronze/             # raw-layer artifacts
├─ silver/             # typed/validated artifacts
├─ gold/               # modeled tables + ai_articles_enriched.csv
└─ warehouse/tech_news.duckdb
```

When the ingestion lifecycle is implemented, **then** extend `Bucket` and create:

```
landing/processing/    # claimed file being processed
landing/archive/       # successfully processed files
landing/failed/        # poison files + error summary
```

Do not create them before that step. `Bucket.ensure()` creates only the
directories listed in `Bucket.directories()`.

DuckDB rules:

- Single writer. One pipeline run at a time; dashboard opens `read_only=True` or
  reads published CSV.
- Pin the DuckDB version in `requirements.txt`.
- Keep the `.duckdb` file in the bucket, never in the repo.

---

## 4. Layer semantics (the core of the project)

Layers are DuckDB schemas **and** folders with published artifacts. Grain is not
storage format. Never conflate them.

| Layer | Grain | Dedupe? | Aggregate? | Content |
|---|---|---|---|---|
| Bronze | 1 source row per file version (`file_hash` + `row_number`) | No | No | Raw strings, append-only, lineage columns |
| Silver | 1 row per entity (e.g. `article_id`) | Yes (bronze → silver) | No | Typed, validated, parse status, diagnostics |
| Gold | 1 row per analytical entity | — | Yes (marts) | Dims, fact, latest/quarterly, wide exports |

Rules:

- **Bronze** stores every column as `VARCHAR`, plus `source_file`, `file_hash`,
  `source_row`, `ingested_at`, `run_id`, `pipeline_version`. It is allowed to be
  redundant. Never clean, dedupe or aggregate in bronze.
- **Silver** is the only place where rows collapse (dedupe by natural key, latest
  `ingested_at` wins). It still does not aggregate. It keeps the raw value next to
  the parsed value and a parse status.
- **Gold** is the only place with aggregation (`latest_arr`, `quarterly_arr`).
  Facts and dims keep keys and lineage.

Example: a corrected `ART0001` arriving in a second file adds a bronze row
(751), does not add a silver row (750, latest wins), and the fact follows silver.

Idempotency keys:

- File ledger: `sha256` of the file bytes; skip a hash that already succeeded.
- Bronze: primary key (`file_hash`, `row_number`); insert-on-conflict-do-nothing.
- Silver: `article_id`; rebuild from the latest bronze version.
- Gold: full refresh from silver at this scale; document the `MERGE` path for
  incremental/cloud.

---

## 5. Parsing rules

### 5.1 Revenue / ARR

Statuses: `VALID`, `MISSING` (empty), `NOT_AVAILABLE` (`N/A`),
`NOT_DISCLOSED`, `PARSE_ERROR`.

Rules:

- Currencies and rates come from `config/currencies.yml` (defaults: `$` USD,
  `€` EUR × 1.1, `£` GBP × 1.27, `¥` JPY ÷ 150); unknown codes fail.
- Ranges (`$10M - $20M`): parse both ends, convert, take the midpoint.
- Formats: `5.2B`, `$5,200,000,000`, `5.2 billion`, `500M USD`, `1215.0M USD`.
- **Suffix trap:** `75000.0M USD` = 75,000 million = **$75B**, not $75M.
- Use `Decimal`, not float; round half-up; return **int** USD.
- Store `arr_usd`, `revenue_raw`, `currency`, `fx_rate_used`, `is_range`,
  `range_low_usd`, `range_high_usd`, `parse_status`.
- Missing/undisclosed values are **not** facts; they remain visible in silver and
  reconciled in the run summary.
- The data was generated from round USD amounts: `£244,094,488 → 310,000,000`
  (309,999,999.76 rounded). Pin this as a golden test.

### 5.2 Dates

- Store `DATE`, not timestamp (avoids timezone drift on `...T00:00:00Z`).
- Families: ISO, ISO with `Z`, `DD Mon YYYY`, `Month DD, YYYY`, numeric `-`,
  numeric `/`.
- Ambiguous numeric dates resolve in two steps: feasibility first (first
  component > 12 → D-M-Y; second > 12 → M-D-Y), then separator convention when
  both are ≤ 12 (`-` → D-M-Y, `/` → M-D-Y). Dash dates can be M-D-Y too
  (`01-23-2023`).
- Flag `date_was_ambiguous` when both components are ≤ 12 (106 rows).
- Do **not** use `dateutil` or locale-dependent `%b`/`%B`; use explicit regex
  and an English month map.
- Derive year, quarter, month; invalid dates → `NULL` + status.

### 5.3 Categories — 19 raw values → 7 canonical

The mapping lives in `config/categories.yml`; the parser is
`src/parsing/categories.py`.

| Canonical | Raw |
|---|---|
| `AI_ML` | Artificial Intelligence, AI/ML, AI & ML, Machine Learning |
| `DATA_ANALYTICS` | Big Data, Analytics, Data Analytics |
| `FINTECH` | Financial Technology, FinTech, Finance |
| `CLOUD` | Cloud Computing, Cloud, Cloud Services |
| `CYBERSECURITY` | Cybersecurity, InfoSec, Security |
| `SOFTWARE` | Software, Enterprise Software |
| `SAAS` | SaaS |

Unknown values must not silently disappear: keep the raw value and a status.

### 5.4 Company resolution

The resolver is `src/resolution/company_matcher.py`; aliases live in
`config/company_aliases.yml`. Statuses: `EXACT`, `ALIAS`, `FUZZY`, `AMBIGUOUS`,
`NOT_IN_METADATA`, `MISSING`.

Order: exact canonical → alias map → normalized exact (lowercase, strip
`Inc./Corp./Ltd.`, punctuation) → fuzzy (ratio ≥ 0.92, unique best, margin ≥ 0.05)
→ `NOT_IN_METADATA`.

- `The Boring Company / SpaceX` is **AMBIGUOUS**; never auto-link.
- Full sample: 665 `EXACT`, 63 `ALIAS`, 3 `AMBIGUOUS`, 19
  `NOT_IN_METADATA`.
- Known aliases: `AWS`, `Amazon Web Services (AWS)` → Amazon Web Services;
  `Azure`, `Microsoft Azure` → Microsoft; `DeepMind`, `Google Deepmind` → Google
  DeepMind; `Meta AI Research`, `Facebook AI Research` → Meta AI; `Nvidia`,
  `NVIDIA Corporation` → NVIDIA; `Open AI`, `OpenAI Inc.` → OpenAI;
  `Databricks Inc.`, `Snowflake Inc.`, `CloudFlare`, `Data Robot`, `Mongo DB`,
  `Palantir Technologies`, `Stripe Inc.` → canonical form.
- Companies absent from metadata (`Cohere`, `Mistral AI`, `Perplexity AI`,
  `Hugging Face`) are kept as dim rows with `is_in_metadata = false` and NULL
  metadata fields; they are listed in the unmatched report.
- `xAI` (absorbed by SpaceX in Feb 2026) and `SpaceXSI` roll up to SpaceX by
  current corporate structure; the sample articles are 2020-2024, so this is a
  deliberate rollup, not an as-of-date identity.
- Never drop articles because metadata is missing.

### 5.5 Metadata caveats

- 9 companies have `is_public`/`stock_ticker` contradictions. Flag
  `metadata_issues`; do not overwrite.
- `founded_year` is synthetic/unreliable (OpenAI 2006, Microsoft 2018). It is
  used only for the required `company_age`; document the caveat.
- `company_age = published_year - founded_year`; negative → NULL + flag.
- Size: `< 10,000` Small; `10,000–30,000` Medium; `> 30,000` Large.

---

## 6. Known dataset facts (use as test fixtures)

- 750 rows; `article_id` unique (`ART0001`–`ART0750`).
- 303 distinct titles; 197 repeat, covering 644 rows. **Never dedupe on title.**
- Revenue: 558 candidate values; 192 non-values (66 empty, 41 `N/A`, 85
  `Not disclosed`); 58 ranges; currencies `$` 351, `¥` 55, `€` 53, `£` 50,
  bare `N M USD` 49.
- Dates: 109 ISO, 123 ISO+`Z`, 141 `D Mon Y`, 120 `Month D, Y`, 146 numeric `-`,
  111 numeric `/`; 106 ambiguous rows; 0 missing.
- Categories: 161 AI_ML, 131 DATA_ANALYTICS, 124 FINTECH, 119 CLOUD,
  104 CYBERSECURITY, 77 SOFTWARE, 34 SAAS.
- Companies: 46 raw names; 21 in metadata; 25 non-exact (21 alias variants /
  66 rows + 4 absent / 19 rows = 85 rows).
- Empty `author` 204; empty `word_count` 69; `summary`/`url` complete.
- CSV is UTF-8 without BOM; use `utf-8-sig` defensively.

---

## 7. Testing contract

- `pytest`, run from the repo root with `python -m pytest`.
- Unit tests per parser, parameterized with real strings from the dataset.
- Golden conversions (e.g. `ART0002 = 310,000,000`).
- Integration reconciliation once the layers exist:
  `bronze = 750`, `silver = 750`, `dim_article = 750`,
  `fact = 558 − parse_errors`, non-ARR = 192, unmatched rows = 85.
- Idempotency: run twice, compare business columns (exclude volatile
  run/time columns).
- Quality assertions: unique PKs, zero orphan FKs, `arr_usd > 0`, category
  domain, AI export ARR > $50M.
- Tests must not depend on the default bucket; use `tmp_path` +
  `YIPIT_BUCKET`/`Bucket(root)`.

---

## 8. Definition of done (per increment)

1. Only files needed by this increment exist.
2. Code is used by the CLI or by another module.
3. Tests added and green.
4. README/commands updated if behavior changed.
5. No generated data inside the repo.
6. If a convention changed, update this skill.

---

## 9. Current state

- `src/config.py`: `Bucket` + `bucket_paths()` + `load_yaml()`;
  `YIPIT_BUCKET` support.
- `config/currencies.yml`: currency symbols and USD multiply/divide factors.
- `src/cli.py`: `init`, `seed`, `run`, `silver`, `info`.
- `src/db/connection.py`: `connect`, `init_schemas`, `initialize_warehouse`,
  `export_table`.
- `src/db/schema.sql`: `bronze`, `silver`, `gold` schemas +
  `bronze.articles_raw` + `silver.articles`.
- `src/build/bronze.py`: `file_sha256`, `read_rows`, `load_articles`.
- `src/build/silver.py`: `build_silver`, latest-version dedupe, full refresh,
  CSV export.
- `src/build/queries_helpers.py`: `QUERIES` mapping for bronze/silver SQL.
- `src/parsing/revenue.py`: `parse_revenue` + `Revenue` (statuses, currencies,
  ranges, half-up rounding).
- `src/parsing/dates.py`: `parse_date` + `ParsedDate` (families, feasibility
  first, ambiguity flag, locale-independent month map).
- `src/parsing/parsing_config.py`: shared statuses, `MONTHS`, `MULTIPLIERS`,
  regex patterns.
- `src/parsing/categories.py`: `parse_category` + `ParsedCategory`; mapping
  loaded from `config/categories.yml`.
- `src/resolution/company_matcher.py`: `CompanyResolver`, `CompanyMatch`, metadata
  loader with `issues`; aliases from `config/company_aliases.yml`.
- Bucket created with sample CSV in `landing/inbox` and metadata in `reference`;
  `bronze.articles_raw` loaded (750 rows) and exported to
  `bronze/articles_raw.csv`; `silver.articles` built and exported to
  `silver/articles.csv`.
- 177 tests passing.
- **Implemented:** bronze layer (see `Skills/bronze_layer.md`); revenue, date
  and category parsers (see `Skills/parsing.md`); company resolution (see
  `Skills/company_resolution.md`); silver layer (see `Skills/silver_layer.md`).
- **Not implemented yet:** gold tables/builders, quality checks, Airflow,
  Docker, semantic search, dashboard.

---

## 10. Recipe: next increments

### 10.1 Bronze (make the first layer real)

Done — see `Skills/bronze_layer.md`.

1. Add table DDL to `src/db/schema.sql`:
   `bronze.articles_raw` with all 10 source columns as `VARCHAR` + lineage
   (`source_file`, `file_hash`, `source_row`, `ingested_at`, `run_id`,
   `pipeline_version`).
2. Add `src/build/bronze.py` with a function that reads the inbox CSV and loads
   the table idempotently (PK `file_hash` + `source_row`).
3. Export `bronze/articles_raw.csv` to the bucket.
4. Add an integration test on a tiny fixture + the 750-row reconciliation.
5. Only then extend the CLI with a `run` command.

### 10.2 Parsers

Done: revenue, dates and categories (`Skills/parsing.md`); company resolution
(`Skills/company_resolution.md`); silver (`Skills/silver_layer.md`). Next: gold.

### 10.3 Silver

Done — see `Skills/silver_layer.md`.

### 10.4 Gold

Add dims + fact + marts (`latest_arr_per_company`, `quarterly_arr`) and the AI
filter. Export one CSV per modeled table plus `ai_articles_enriched.csv`.
Add `ops` tables only when quality/run telemetry is implemented.

### 10.5 Orchestration / bonus

Thin Airflow DAG (one task calls the CLI/package). Docker when the local pipeline
is stable. Semantic search last-but-one; dashboard last (optional).

---

## 11. Anti-patterns

- Creating empty packages, placeholder dirs, `__init__.py`, `__main__.py`,
  `pyproject.toml` or `requirements-dev.txt` "for completeness".
- `@dataclass`/`@property` for a two-field config object.
- Floats for money; `dateutil` guessing; dropping invalid rows.
- Deduping bronze; aggregating silver; joining companies naively by name.
- Writing the DuckDB file or exports into the repository.
- Business logic inside the Airflow DAG.
- Inventing directories (`helper/`, `utils/`) before there is code for them.

---

## 12. References

- Layout inspiration (structure only, not every file):
  https://github.com/RicGary/Fast_project_build
- Architecture debate and open decisions:
  `Obsidian/YipitData - Documentation/Personal/Thought Processing.md`
  (read-only unless the user asks to update it).
