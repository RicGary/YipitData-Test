"""Export ``ai_articles_enriched.csv``: the AI filter view plus a text embedding.

The embedding is computed from ``title + summary`` with all-MiniLM-L6-v2 through
fastembed (ONNX runtime, no PyTorch). The model is loaded only when this export
runs, so the rest of the pipeline does not need it.
"""

import csv
import json
import os

from src.config import bucket_paths
from src.db.connection import connect

EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

EXPORT_COLUMNS = (
    "article_id",
    "title",
    "company_name",
    "published_date",
    "category",
    "arr_usd",
    "summary",
    "url",
    "industry",
    "founded_year",
    "headquarters",
    "employee_count",
    "is_public",
    "stock_ticker",
    "company_age",
    "company_size_category",
    "embedding",
)


def embedding_text(title, summary):
    return " ".join(part for part in (title, summary) if part)


def embed_texts(texts):
    """Return one embedding vector (list of floats) per text."""
    from fastembed import TextEmbedding

    model = TextEmbedding(model_name=EMBEDDING_MODEL)
    return [vector.tolist() for vector in model.embed(texts)]


def export_ai_articles(paths=None, embedder=None):
    """Write ``gold/ai_articles_enriched.csv`` and return its path and row count.

    ``embedder`` maps a list of texts to a list of vectors; it defaults to the
    fastembed model and exists so tests can avoid downloading it.
    """
    paths = (paths or bucket_paths()).ensure()
    embedder = embedder or embed_texts

    connection = connect(paths, read_only=True)
    try:
        rows = connection.execute(
            f"SELECT {', '.join(EXPORT_COLUMNS[:-1])} "
            "FROM gold.v_ai_articles ORDER BY article_id"
        ).fetchall()
    finally:
        connection.close()

    title_index = EXPORT_COLUMNS.index("title")
    summary_index = EXPORT_COLUMNS.index("summary")
    texts = [
        embedding_text(row[title_index], row[summary_index]) for row in rows
    ]
    vectors = embedder(texts) if texts else []

    path = paths.gold / "ai_articles_enriched.csv"
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(EXPORT_COLUMNS)
        for row, vector in zip(rows, vectors):
            writer.writerow([*row, json.dumps(vector)])
    os.replace(temporary, path)
    return {"path": path, "rows": len(rows)}
