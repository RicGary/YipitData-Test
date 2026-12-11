"""Map the messy ``category`` column onto the canonical taxonomy.

The raw-to-canonical mapping is business data and lives in
``config/categories.yml``. Unknown labels return status ``UNKNOWN`` so they stay
visible instead of silently disappearing.
"""

from typing import NamedTuple

from src.config import load_yaml
from src.parsing.parsing_config import MISSING, UNKNOWN, VALID


class ParsedCategory(NamedTuple):
    status: str
    category: str | None


def _normalize(value):
    return " ".join(str(value).strip().lower().split())


def _load_categories():
    raw = load_yaml("categories.yml").get("categories", {})
    categories = {}
    lookup = {}

    for canonical, values in raw.items():
        canonical = str(canonical).strip().upper()
        if not canonical:
            raise ValueError("category name cannot be empty")
        if canonical in categories:
            raise ValueError(f"duplicate category: {canonical}")

        if isinstance(values, str):
            values = [values]
        values = values or []
        if not values:
            raise ValueError(f"{canonical}: at least one raw value is required")

        categories[canonical] = tuple(str(value) for value in values)
        for value in values:
            key = _normalize(value)
            if not key:
                raise ValueError(f"{canonical}: empty raw category")
            if key in lookup:
                raise ValueError(f"duplicate category mapping: {value}")
            lookup[key] = canonical

    if not categories:
        raise ValueError("no categories configured")

    return categories, lookup


CATEGORIES, CATEGORY_LOOKUP = _load_categories()


def parse_category(raw):
    """Return the canonical category or a missing/unknown status."""
    if raw is None:
        return ParsedCategory(MISSING, None)

    text = str(raw).strip()
    if not text:
        return ParsedCategory(MISSING, None)

    canonical = CATEGORY_LOOKUP.get(_normalize(text))
    if canonical is None:
        return ParsedCategory(UNKNOWN, None)

    return ParsedCategory(VALID, canonical)
