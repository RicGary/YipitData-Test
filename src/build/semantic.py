"""Semantic similarity over the articles (cosine similarity).

Every article is embedded from ``title + summary``. Vectors are normalized, so
the cosine similarity of two articles is their dot product.

``find_similar_articles`` can also take SQL filters (category, industry, dates,
minimum ARR). Filters run in DuckDB over ``gold.v_arr_observations``; only the
matching articles are embedded and ranked. This is the hybrid search: SQL
filters first, vector similarity on what is left.
"""

import numpy as np

from src.build.embeddings import embed_texts, embedding_text
from src.config import bucket_paths
from src.db.connection import connect

# Filter name -> SQL condition. Values are bound as parameters, never inlined.
FILTER_CONDITIONS = {
    "category": "category = ?",
    "industry_std": "industry_std = ?",
    "date_from": "published_date >= CAST(? AS DATE)",
    "date_to": "published_date <= CAST(? AS DATE)",
    "min_arr": "arr_usd >= CAST(? AS BIGINT)",
}


def normalize(matrix):
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.maximum(norms, 1e-12)


def filter_conditions(filters):
    """Return (conditions, parameters) for the non-None filters."""
    conditions = []
    parameters = []
    for name, value in filters.items():
        if value is None:
            continue
        if name not in FILTER_CONDITIONS:
            raise ValueError(f"unknown filter: {name}")
        conditions.append(FILTER_CONDITIONS[name])
        parameters.append(value)
    return conditions, parameters


def build_corpus(connection, embedder, filters=None):
    """Return (article_ids, normalized vectors) for the articles to search.

    Without filters the corpus is every silver article. With filters it is the
    matching rows of ``gold.v_arr_observations`` (the view carries the article
    text plus company, date, category, industry and ARR).
    """
    conditions, parameters = filter_conditions(filters or {})
    if conditions:
        sql = (
            "SELECT article_id, title, summary FROM gold.v_arr_observations "
            f"WHERE {' AND '.join(conditions)} ORDER BY article_id"
        )
    else:
        sql = "SELECT article_id, title, summary FROM silver.articles ORDER BY article_id"

    rows = connection.execute(sql, parameters).fetchall()
    ids = [row[0] for row in rows]
    if not ids:
        return ids, np.zeros((0, 0))
    texts = [embedding_text(row[1], row[2]) for row in rows]
    return ids, normalize(np.array(embedder(texts), dtype=float))


def top_similar(ids, vectors, k=3):
    """For each article, the k most similar other articles, best first."""
    similarity = vectors @ vectors.T
    result = {}
    for i, article_id in enumerate(ids):
        order = np.argsort(-similarity[i], kind="stable")
        result[article_id] = [ids[j] for j in order if j != i][:k]
    return result


def find_similar_articles(
    query_text,
    top_k=5,
    paths=None,
    embedder=None,
    category=None,
    industry_std=None,
    date_from=None,
    date_to=None,
    min_arr=None,
):
    """Return up to ``top_k`` (article_id, cosine score) pairs for ``query_text``.

    The keyword filters are optional and can be combined. When any is given, the
    candidates are limited to matching ARR observations; otherwise every silver
    article is searched. ``min_arr`` is inclusive.
    """
    paths = paths or bucket_paths()
    embedder = embedder or embed_texts
    filters = {
        "category": category,
        "industry_std": industry_std,
        "date_from": date_from,
        "date_to": date_to,
        "min_arr": min_arr,
    }

    connection = connect(paths, read_only=True)
    try:
        ids, vectors = build_corpus(connection, embedder, filters=filters)
    finally:
        connection.close()
    if not ids:
        return []

    query = normalize(np.array(embedder([query_text]), dtype=float))[0]
    scores = vectors @ query
    order = np.argsort(-scores, kind="stable")[:top_k]
    return [(ids[j], float(scores[j])) for j in order]
