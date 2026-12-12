# Skill: Company Resolution

**Scope:** match the raw `company_name` from each article against the company
metadata, with explicit aliases and a conservative fuzzy fallback. The metadata
is enriched later; this layer only resolves identity and flags problems.

## Why this is not in `parsing/`

`src/parsing/` contains pure field normalizers (revenue, date, category): string
in, typed value out, no reference dataset. Company resolution loads the metadata
and alias config, validates metadata issues, scores fuzzy candidates and decides
identity (`AMBIGUOUS` / `NOT_IN_METADATA`). That is entity resolution, not field
parsing; it also feeds `dim_company`, not only `silver.articles`. Keeping the
boundary makes both layers easier to test and explain.

---

## 1. Inputs

- `reference/company_metadata.json` (seeded from `Samples/` into the bucket), or
  an explicit path in tests.
- `config/company_aliases.yml`: raw name → canonical metadata name. The special
  target `AMBIGUOUS` means "do not auto-link".
- Raw `company_name` from each article.

The metadata is synthetic and must not be "corrected": inconsistencies are
flagged in `CompanyMetadata.issues` and carried forward.

---

## 2. Resolution order

1. **Exact** match on the metadata key.
2. **Alias** lookup using the normalized raw name.
3. **Normalized exact**: lowercase, punctuation removed, legal suffix stripped
   (`Inc`, `Corp`, `Corporation`, `Ltd`, `LLC`), `&` → `and`.
4. **Fuzzy**: `difflib.SequenceMatcher` on normalized names, with
   `score >= 0.92`, unique best, and a margin of `>= 0.05` over the runner-up.
5. Otherwise **NOT_IN_METADATA**.

`AMBIGUOUS` is checked at the alias step and never fuzzy-matched.

---

## 3. Result

`resolve(raw_name) -> CompanyMatch`

| Field | Meaning |
|---|---|
| `status` | `EXACT`, `ALIAS`, `FUZZY`, `AMBIGUOUS`, `NOT_IN_METADATA`, `MISSING` |
| `company_name` | canonical metadata name, or `None` |
| `match_score` | 1.0 for exact/alias, the ratio for fuzzy, `None` for ambiguous/missing |
| `is_in_metadata` | true only for exact/alias/fuzzy |

Statuses:

- `EXACT`: raw name is a metadata key (or normalizes to one).
- `ALIAS`: explicit config entry.
- `FUZZY`: safe automatic match above the threshold/margin.
- `AMBIGUOUS`: multi-entity string (e.g. `The Boring Company / SpaceX`); no link.
- `NOT_IN_METADATA`: known companies absent from metadata
  (`Cohere`, `Mistral AI`, `Perplexity AI`, `Hugging Face`) or unsafe
  candidates.
- `MISSING`: empty/None.

---

## 4. Aliases

`config/company_aliases.yml` currently has 22 labels covering the sample alias
variants, the xAI/SpaceXSI rollup and the ambiguous string:

- AWS / Amazon Web Services (AWS) → Amazon Web Services
- Azure / Microsoft Azure → Microsoft
- DeepMind / Google Deepmind → Google DeepMind
- Meta AI Research / Facebook AI Research → Meta AI
- Nvidia / NVIDIA Corporation → NVIDIA
- Open AI / OpenAI Inc. → OpenAI
- Databricks Inc. → Databricks
- Snowflake Inc. → Snowflake
- CloudFlare → Cloudflare
- Data Robot → DataRobot
- Mongo DB → MongoDB
- Palantir Technologies → Palantir
- Stripe Inc. → Stripe
- xAI / SpaceXSI → SpaceX (absorbed Feb 2026, rebranded Jul 2026; the sample
  articles are 2020-2024, so this is a current-structure rollup, not an
  as-of-date identity)
- The Boring Company / SpaceX → `AMBIGUOUS`

The loader normalizes keys, allows two aliases with the same target (e.g.
`Nvidia` and `NVIDIA Corporation`), and rejects conflicting targets. The
resolver validates that every non-ambiguous target exists in metadata.

---

## 5. Metadata validation

`load_company_metadata(path)` returns `CompanyMetadata` with the source fields
plus `issues`:

- `PRIVATE_WITH_TICKER`: `is_public=false` but `stock_ticker` is set.
- `PUBLIC_WITHOUT_TICKER`: `is_public=true` but `stock_ticker` is null.

The sample has 9 flagged companies (4 private-with-ticker, 5
public-without-ticker). The source values are kept; only the flag is added.
`founded_year` is synthetic/unreliable and is only used later for
`company_age`, with a documented caveat.

---

## 6. Code map

| File | Responsibility |
|---|---|
| `src/resolution/company_matcher.py` | normalization, loaders, `CompanyResolver`, `CompanyMatch` |
| `config/company_aliases.yml` | raw name → canonical / `AMBIGUOUS` |
| `tests/test_company_matcher.py` | aliases, fuzzy, ambiguous, unmatched, metadata issues, full sample |

---

## 7. Test evidence

- 189 tests pass (`python -m pytest`).
- Full sample (750 rows, 46 distinct names):
  - `EXACT` 665
  - `ALIAS` 63
  - `AMBIGUOUS` 3 (`The Boring Company / SpaceX`)
  - `NOT_IN_METADATA` 19 (4 absent companies)
  - `FUZZY` 0
  - `MISSING` 0
- Golden: `ART0001 → Scale AI`, `ART0700 → NVIDIA`, `ART0715 → NOT_IN_METADATA`,
  `ART0734 → AMBIGUOUS`, `ART0749 → SpaceX` (xAI).
- Fuzzy: `Microsft → Microsoft`, `Databriks → Databricks`; `Anthropik` stays
  unmatched (score below threshold).

---

## 8. Next step

The silver layer will:

1. dedupe bronze by `article_id`;
2. apply revenue/date/category parsers;
3. apply this resolver and attach `match_status`/`match_score`;
4. keep unmatched and ambiguous companies visible in the model and in an
   unmatched report.

Gold will turn unresolved companies into dim rows with
`is_in_metadata=false` (metadata fields null), never drop the article.

---

## 9. Anti-patterns

- Joining on the raw company name (loses 85 rows / 11%).
- Auto-linking `The Boring Company / SpaceX` to SpaceX.
- Lowering the fuzzy threshold to "make it match"; flag unmatched instead.
- Dropping articles because the company is absent from metadata.
- Overwriting metadata values or hiding the `is_public`/ticker contradictions.
- Fuzzy-matching without normalization (case, punctuation, legal suffix).
