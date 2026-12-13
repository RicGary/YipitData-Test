import csv
import json
from pathlib import Path

import numpy as np
import pytest

from src.build.ai_export import export_ai_articles
from src.build.bronze import EXPECTED_COLUMNS, load_articles
from src.build.gold import build_gold
from src.build.semantic import (
    filter_conditions,
    find_similar_articles,
    normalize,
    top_similar,
)
from src.build.silver import build_silver
from src.config import Bucket, SAMPLES_DIR


def keyword_embedder(texts):
    """Deterministic 3-dimensional vectors: 'alpha', 'beta', anything else."""
    vectors = []
    for text in texts:
        lower = text.lower()
        if "alpha" in lower:
            vectors.append([1.0, 0.0, 0.0])
        elif "beta" in lower:
            vectors.append([0.0, 1.0, 0.0])
        else:
            vectors.append([0.0, 0.0, 1.0])
    return vectors


def build_corpus_bucket(tmp_path: Path, rows) -> Bucket:
    bucket = Bucket(tmp_path / "bucket").ensure()
    batch = bucket.inbox / "batch.csv"
    with batch.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(EXPECTED_COLUMNS)
        for i, (article_id, title, category, company, published, revenue) in enumerate(rows, 1):
            writer.writerow(
                [article_id, title, company, published, category, revenue,
                 f"Summary {article_id}", f"https://example.com/{article_id}",
                 "John", str(i)]
            )
    load_articles(batch, bucket)
    meta = SAMPLES_DIR / "company_metadata.json"
    build_silver(bucket, metadata_path=meta)
    build_gold(bucket, metadata_path=meta)
    return bucket


def test_top_similar_excludes_self_and_orders_by_score() -> None:
    ids = ["a", "b", "c"]
    vectors = normalize(np.array([[1.0, 0.0], [0.9, 0.1], [0.0, 1.0]]))

    result = top_similar(ids, vectors, k=2)

    assert result["a"] == ["b", "c"]
    assert result["b"] == ["a", "c"]
    assert "a" not in result["a"]


def test_find_similar_articles_ranks_by_cosine(tmp_path: Path) -> None:
    bucket = build_corpus_bucket(
        tmp_path,
        [
            ("ART1", "Alpha launch", "AI/ML", "OpenAI", "2023-01-01", "$1.0M"),
            ("ART2", "Alpha update", "AI/ML", "OpenAI", "2023-01-02", "$1.0M"),
            ("ART3", "Beta report", "AI/ML", "OpenAI", "2023-01-03", "$1.0M"),
            ("ART4", "Gamma note", "AI/ML", "OpenAI", "2023-01-04", "$1.0M"),
        ],
    )

    results = find_similar_articles(
        "alpha question", top_k=2, paths=bucket, embedder=keyword_embedder
    )

    assert [article_id for article_id, _ in results] == ["ART1", "ART2"]
    assert all(abs(score - 1.0) < 1e-9 for _, score in results)


def test_find_similar_articles_filters_then_ranks(tmp_path: Path) -> None:
    bucket = build_corpus_bucket(
        tmp_path,
        [
            ("ART1", "Alpha launch", "AI/ML", "OpenAI", "2023-01-01", "$100.0M"),
            ("ART2", "Alpha report", "FinTech", "Stripe", "2023-01-03", "$100.0M"),
            ("ART3", "Beta note", "AI/ML", "OpenAI", "2023-01-02", "$100.0M"),
        ],
    )

    unfiltered = find_similar_articles(
        "alpha question", top_k=5, paths=bucket, embedder=keyword_embedder
    )
    assert [article_id for article_id, _ in unfiltered] == ["ART1", "ART2", "ART3"]

    # ART2 is a closer match than ART3 but is excluded by the SQL filter, so the
    # final ranking is similarity over the filtered candidates only.
    filtered = find_similar_articles(
        "alpha question",
        top_k=5,
        paths=bucket,
        embedder=keyword_embedder,
        category="AI_ML",
    )
    assert [article_id for article_id, _ in filtered] == ["ART1", "ART3"]
    assert filtered[0][1] == pytest.approx(1.0)
    assert filtered[1][1] == pytest.approx(0.0)


def test_find_similar_articles_combines_date_and_min_arr(tmp_path: Path) -> None:
    bucket = build_corpus_bucket(
        tmp_path,
        [
            ("ART1", "Alpha launch", "AI/ML", "OpenAI", "2023-01-01", "$10.0M"),
            ("ART2", "Alpha update", "AI/ML", "OpenAI", "2023-06-01", "$100.0M"),
            ("ART3", "Alpha report", "AI/ML", "OpenAI", "2023-06-01", "$10.0M"),
        ],
    )

    results = find_similar_articles(
        "alpha question",
        paths=bucket,
        embedder=keyword_embedder,
        date_from="2023-06-01",
        min_arr=50_000_000,
    )

    assert [article_id for article_id, _ in results] == ["ART2"]


def test_find_similar_articles_returns_empty_when_filter_matches_nothing(
    tmp_path: Path,
) -> None:
    bucket = build_corpus_bucket(
        tmp_path,
        [("ART1", "Alpha launch", "AI/ML", "OpenAI", "2023-01-01", "$100.0M")],
    )

    assert (
        find_similar_articles(
            "alpha", paths=bucket, embedder=keyword_embedder, date_from="2030-01-01"
        )
        == []
    )


def test_unknown_filter_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown filter"):
        filter_conditions({"bogus": "x"})


def test_ai_export_has_top_similar_articles(tmp_path: Path) -> None:
    bucket = build_corpus_bucket(
        tmp_path,
        [
            ("ART1", "Alpha launch", "AI/ML", "Anthropic", "2023-01-01", "$100.0M"),
            ("ART2", "Alpha update", "AI/ML", "Anthropic", "2023-01-02", "$100.0M"),
            ("ART3", "Beta report", "FinTech", "Stripe", "2023-01-03", "$1.0M"),
            ("ART4", "Gamma note", "FinTech", "Stripe", "2023-01-04", "$1.0M"),
        ],
    )

    result = export_ai_articles(bucket, embedder=keyword_embedder)

    with result["path"].open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert [row["article_id"] for row in rows] == ["ART1", "ART2"]
    top = json.loads(rows[0]["top_similar_articles"])
    assert "ART1" not in top
    assert top[0] == "ART2"
    assert len(top) == 3
    assert len(json.loads(rows[0]["embedding"])) == 3
