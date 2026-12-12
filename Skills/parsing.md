# Skill: Parsing — Revenue, Dates and Categories

**Scope:** pure functions that turn messy source strings into typed values plus
audit metadata. Parsers do not touch the database; the silver layer consumes
them and stores both the parsed value and the raw string.

This skill covers the revenue/ARR parser, the date parser and the category
taxonomy mapping.

---

## 1. Shared conventions

- Parsers are **pure**: input string → result object. No DB, no file writes.
- The raw source string is always preserved by the caller; the parser never
  overwrites or discards it.
- Non-parseable or missing values return a **status**, never a fake value.
- Money uses `Decimal`, never `float`.
- Dates are `datetime.date`, never timestamps.
- Statuses and grammar live in **code** (`src/parsing/parsing_config.py`).
  Rates, symbols, aliases and taxonomies live in **config** (`config/`), because
  they are data that changes.
- Tests use real strings from the 750-row sample and reconcile exact counts.

---

## 2. Revenue / ARR parser

`src/parsing/revenue.py` → `parse_revenue(raw) -> Revenue`

```python
Revenue(
    status="VALID",
    usd=310000000,
    currency="GBP",
    fx_rate=1.27,
    is_range=False,
    range_low_usd=None,
    range_high_usd=None,
)
```

Statuses: `VALID`, `MISSING`, `NOT_AVAILABLE`, `NOT_DISCLOSED`,
`PARSE_ERROR`.

| Input | Status |
|---|---|
| `None`, empty, whitespace, `None`/`null`/`nan`, `-` | `MISSING` |
| `N/A`, `NA`, `Not available` | `NOT_AVAILABLE` |
| `Not disclosed`, `Undisclosed` | `NOT_DISCLOSED` |
| Recognized amount | `VALID` |
| Anything else, non-positive, mixed currencies | `PARSE_ERROR` |

Rules:

- Currency symbols and factors come from `config/currencies.yml`:
  USD `$`, EUR `€` ×1.1, GBP `£` ×1.27, JPY `¥` ÷150. Text codes
  `USD/EUR/GBP/JPY` are accepted too.
- No currency → USD (e.g. `5.2B`).
- Multipliers: `K/M/B/T` or `thousand/million/billion/trillion`.
- **Trap:** `75000.0M USD` = 75,000 million = **$75B**, not $75M.
- Ranges: split on `-`, `–`, `—` or `to`; convert both ends; midpoint. If one
  end omits the currency it inherits the other; conflicting currencies fail.
- Reversed ranges are swapped before the midpoint.
- Round half-up to integer USD; non-positive or rounds to $0 → `PARSE_ERROR`.

Examples:

| Raw | USD |
|---|---|
| `£244,094,488` | 310,000,000 |
| `€1,090,909,091` | 1,200,000,000 |
| `¥360,000,000,000` | 2,400,000,000 |
| `$0.135B` | 135,000,000 |
| `$1.480 billion` | 1,480,000,000 |
| `$90.2M - $99.8M` | 95,000,000 |
| `$1.188B - $1.312B` | 1,250,000,000 |

### Adding a currency

Edit `config/currencies.yml`; no parser change is needed:

```yaml
  CAD:
    symbol: "C$"
    multiply: "0.74"
```

The loader validates: exactly one of `multiply`/`divide`, positive factor,
unique symbols, `USD` present. Longer symbols are replaced first (`C$` before
`$`). Unknown 3-letter codes → `PARSE_ERROR`.

The rate used is returned as `fx_rate` and must be stored per observation so a
future rate change does not rewrite history.

---

## 3. Date parser

`src/parsing/dates.py` → `parse_date(raw) -> ParsedDate`

```python
ParsedDate(
    status="VALID",
    date=date(2023, 1, 23),
    year=2023,
    quarter=1,
    month=1,
    ambiguous=False,
    format="NUMERIC_DASH",
)
```

Statuses: `VALID`, `MISSING`, `INVALID`.

Accepted families:

| Family | Example | `format` |
|---|---|---|
| ISO date | `2023-02-07` | `ISO` |
| ISO timestamp | `2020-09-27T00:00:00Z` | `ISO_TIMESTAMP` |
| Day Month Year | `21 Feb 2020` | `D_MON_Y` |
| Month Day, Year | `August 15, 2023` | `MONTH_D_Y` |
| Numeric dash | `23-08-2023` | `NUMERIC_DASH` |
| Numeric slash | `12/28/2021` | `NUMERIC_SLASH` |

Numeric resolution (important):

1. **Feasibility first.** If the first component is > 12, it must be D-M-Y
   (`23-08-2023`). If the second is > 12, it must be M-D-Y
   (`01-23-2023`, `12/28/2021`).
2. **Then convention** for the ambiguous cases where both are ≤ 12:
   `-` → D-M-Y (EU), `/` → M-D-Y (US).
3. Ambiguous rows get `ambiguous=True` so the assumption is auditable.

The sample has 106 ambiguous rows. Do not assume “dash is always D-M-Y”: the
corpus contains `01-23-2023` and `11-13-2024`, which are M-D-Y.

Other rules:

- Month names use an explicit English map (`Jan`/`January`, ..., incl. `Sept`),
  so parsing does not depend on the OS locale. Do **not** use `%b`/`%B`.
- `date(...)` validates calendar dates (leap years, 30/31-day months).
- ISO timestamps keep only the date part; time zones do not shift the date.
- Derive `year`, `quarter` (calendar), `month`.
- Missing/empty → `MISSING`; impossible/unknown → `INVALID`.

Examples:

| Raw | Date |
|---|---|
| `23-08-2023` | 2023-08-23 |
| `01-23-2023` | 2023-01-23 |
| `04-05-2021` | 2021-05-04 (ambiguous, D-M-Y) |
| `02/09/2023` | 2023-02-09 (ambiguous, M-D-Y) |
| `12/28/2021` | 2021-12-28 |
| `October 25, 2021` | 2021-10-25 |
| `2021-09-11T00:00:00Z` | 2021-09-11 |

---

## 4. Category parser

`src/parsing/categories.py` → `parse_category(raw) -> ParsedCategory`

```python
ParsedCategory(status="VALID", category="AI_ML")
```

The raw -> canonical mapping is business data in `config/categories.yml`:

| Canonical | Raw labels |
|---|---|
| `AI_ML` | Artificial Intelligence, AI/ML, AI & ML, Machine Learning |
| `DATA_ANALYTICS` | Big Data, Analytics, Data Analytics |
| `FINTECH` | Financial Technology, FinTech, Finance |
| `CLOUD` | Cloud Computing, Cloud, Cloud Services |
| `CYBERSECURITY` | Cybersecurity, InfoSec, Security |
| `SOFTWARE` | Software, Enterprise Software |
| `SAAS` | SaaS |

Statuses: `VALID`, `MISSING`, `UNKNOWN`.

- Lookup is case- and whitespace-insensitive (`"  Data   Analytics "` works).
- Unknown labels return `UNKNOWN` and `category=None`; they are never silently
  dropped.
- The loader rejects duplicate mappings, empty categories and duplicate
  canonical names at import time.
- Adding a category is a config change; no parser code change.

---

## 5. Code map

| File | Responsibility |
|---|---|
| `src/parsing/parsing_config.py` | shared statuses, month map, multipliers, regex patterns |
| `src/parsing/revenue.py` | `parse_revenue`, `Revenue`, currency loading, helpers |
| `src/parsing/dates.py` | `parse_date`, `ParsedDate`, resolution, helpers |
| `src/parsing/categories.py` | `parse_category`, `ParsedCategory`, taxonomy loading |
| `config/currencies.yml` | currency codes, symbols, multiply/divide factors |
| `config/categories.yml` | 19 raw labels -> 7 canonical values |
| `src/config.py` | `load_yaml` |
| `tests/test_revenue.py` | unit cases + full-sample reconciliation |
| `tests/test_dates.py` | unit cases + full-sample reconciliation |
| `tests/test_categories.py` | unit cases + full-sample reconciliation |

---

## 6. Test evidence

- 189 tests pass (`python -m pytest`).
- Revenue, full sample:
  - `VALID` 558, `MISSING` 66, `NOT_AVAILABLE` 41, `NOT_DISCLOSED` 85,
    `PARSE_ERROR` 0.
  - Golden: `ART0002 → 310,000,000`, `ART0007 → 75,000,000,000`,
    `ART0021 → 2,400,000,000`, `ART0750 → 135,000,000`.
- Dates, full sample:
  - `VALID` 750, `MISSING` 0, `INVALID` 0.
  - Ambiguous: 106 rows.
  - Formats: ISO 109, ISO_TIMESTAMP 123, D_MON_Y 141, MONTH_D_Y 120,
    NUMERIC_DASH 146, NUMERIC_SLASH 111.
  - Golden: `ART0013 → 2023-08-23`, `ART0713 → 2023-01-23`,
    `ART0748 → 2024-11-13`.
- Categories, full sample:
  - `VALID` 750, `UNKNOWN` 0, `MISSING` 0.
  - `AI_ML` 161, `DATA_ANALYTICS` 131, `FINTECH` 124, `CLOUD` 119,
    `CYBERSECURITY` 104, `SOFTWARE` 77, `SAAS` 34.

---

## 7. Next step

Company identity resolution (aliases, fuzzy matching, unmatched report), then the
silver layer applies revenue + date + category and attaches the statuses to
`silver.articles`.

---

## 8. Anti-patterns

- Floats for money; `dateutil` or locale-dependent month parsing.
- Treating missing/undisclosed as `0` or dropping those rows.
- Treating `PARSE_ERROR`/`INVALID` as valid; always keep them visible.
- Dropping unknown categories instead of flagging them.
- Assuming `-` always means D-M-Y; feasibility comes first.
- Moving statuses or regex to config; they are code contracts/behavior.
- Reusing parsed values as audit values; always keep the raw string.
