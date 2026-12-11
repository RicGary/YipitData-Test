"""Resolve article company names against the company metadata.

Resolution is deterministic and auditable:

1. exact name;
2. explicit alias (``config/company_aliases.yml``);
3. normalized exact (case, punctuation, legal suffix);
4. fuzzy match (unique best, high score, clear margin);
5. otherwise ``NOT_IN_METADATA``.

``AMBIGUOUS`` is a deliberate non-match for strings that name more than one
entity. The metadata is never rewritten: inconsistencies are reported as
``issues`` and carried forward.
"""

import json
from difflib import SequenceMatcher
from pathlib import Path
from typing import NamedTuple

from src.config import bucket_paths, load_yaml

EXACT = "EXACT"
ALIAS = "ALIAS"
FUZZY = "FUZZY"
AMBIGUOUS = "AMBIGUOUS"
AMBIGUOUS_TARGET = "AMBIGUOUS"
NOT_IN_METADATA = "NOT_IN_METADATA"
MISSING = "MISSING"

PUBLIC_WITHOUT_TICKER = "PUBLIC_WITHOUT_TICKER"
PRIVATE_WITH_TICKER = "PRIVATE_WITH_TICKER"

FUZZY_THRESHOLD = 0.92
FUZZY_MARGIN = 0.05

LEGAL_SUFFIXES = (" inc", " corp", " corporation", " ltd", " llc")
REQUIRED_FIELDS = (
    "founded_year",
    "headquarters",
    "employee_count",
    "industry",
    "is_public",
    "stock_ticker",
)


class CompanyMetadata(NamedTuple):
    name: str
    founded_year: int
    headquarters: str
    employee_count: int
    industry: str
    is_public: bool
    stock_ticker: str | None
    issues: tuple[str, ...]


class CompanyMatch(NamedTuple):
    status: str
    company_name: str | None
    match_score: float | None
    is_in_metadata: bool


def normalize_company_name(name):
    """Normalize for comparison without losing the original value."""
    text = " ".join(str(name).strip().lower().split())
    text = text.replace("&", " and ")
    text = text.replace(".", " ").replace(",", " ")
    text = " ".join(text.split())

    for suffix in LEGAL_SUFFIXES:
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
            break

    return text


def load_company_metadata(path=None):
    path = Path(path) if path else bucket_paths().reference / "company_metadata.json"
    raw = json.loads(path.read_text(encoding="utf-8"))

    metadata = {}
    for name, fields in raw.items():
        missing = [field for field in REQUIRED_FIELDS if field not in fields]
        if missing:
            raise ValueError(f"{name}: missing metadata fields {missing}")
        if not isinstance(fields["is_public"], bool):
            raise ValueError(f"{name}: is_public must be boolean")

        ticker = fields["stock_ticker"]
        if ticker is not None:
            ticker = str(ticker).strip() or None

        issues = []
        if fields["is_public"] and not ticker:
            issues.append(PUBLIC_WITHOUT_TICKER)
        if not fields["is_public"] and ticker:
            issues.append(PRIVATE_WITH_TICKER)

        metadata[name] = CompanyMetadata(
            name=name,
            founded_year=int(fields["founded_year"]),
            headquarters=str(fields["headquarters"]),
            employee_count=int(fields["employee_count"]),
            industry=str(fields["industry"]),
            is_public=fields["is_public"],
            stock_ticker=ticker,
            issues=tuple(issues),
        )

    if not metadata:
        raise ValueError("company metadata is empty")
    return metadata


def load_company_aliases():
    raw = load_yaml("company_aliases.yml").get("aliases", {})
    if not isinstance(raw, dict):
        raise ValueError("company_aliases.yml: aliases must be a mapping")

    aliases = {}
    for alias, canonical in raw.items():
        key = normalize_company_name(alias)
        if not key:
            raise ValueError(f"empty company alias: {alias!r}")

        canonical = str(canonical).strip()
        if not canonical:
            raise ValueError(f"{alias!r}: alias target is empty")
        if key in aliases and aliases[key] != canonical:
            raise ValueError(f"conflicting alias for {alias!r}")
        aliases[key] = canonical

    if not aliases:
        raise ValueError("company_aliases.yml: no aliases configured")
    return aliases


class CompanyResolver:
    def __init__(self, metadata, aliases):
        self.metadata = dict(metadata)
        self.aliases = dict(aliases)
        self._by_normalized = {}

        for name in self.metadata:
            key = normalize_company_name(name)
            if key in self._by_normalized:
                raise ValueError(f"duplicate normalized company name: {name!r}")
            self._by_normalized[key] = name

        for alias_key, canonical in self.aliases.items():
            if canonical != AMBIGUOUS_TARGET and canonical not in self.metadata:
                raise ValueError(
                    f"alias {alias_key!r} points to unknown company {canonical!r}"
                )

        self._fuzzy_candidates = [
            (key, name) for key, name in self._by_normalized.items()
        ]

    def resolve(self, raw_name):
        if raw_name is None:
            return CompanyMatch(MISSING, None, None, False)

        text = str(raw_name).strip()
        if not text:
            return CompanyMatch(MISSING, None, None, False)

        if text in self.metadata:
            return CompanyMatch(EXACT, text, 1.0, True)

        key = normalize_company_name(text)
        if not key:
            return CompanyMatch(MISSING, None, None, False)

        canonical = self.aliases.get(key)
        if canonical == AMBIGUOUS_TARGET:
            return CompanyMatch(AMBIGUOUS, None, None, False)
        if canonical is not None:
            return CompanyMatch(ALIAS, canonical, 1.0, True)

        if key in self._by_normalized:
            return CompanyMatch(EXACT, self._by_normalized[key], 1.0, True)

        best_name = None
        best_score = 0.0
        second_score = 0.0
        for candidate_key, name in self._fuzzy_candidates:
            score = SequenceMatcher(None, key, candidate_key).ratio()
            if score > best_score:
                second_score = best_score
                best_score = score
                best_name = name
            elif score > second_score:
                second_score = score

        if (
            best_name is not None
            and best_score >= FUZZY_THRESHOLD
            and best_score - second_score >= FUZZY_MARGIN
        ):
            return CompanyMatch(FUZZY, best_name, best_score, True)

        return CompanyMatch(
            NOT_IN_METADATA, None, best_score or None, False
        )


def load_resolver(metadata_path=None):
    return CompanyResolver(
        load_company_metadata(metadata_path), load_company_aliases()
    )
