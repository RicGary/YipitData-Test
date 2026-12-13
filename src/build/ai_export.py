"""Export ``ai_articles_enriched.csv``: the AI filter view plus embeddings.

Each AI article gets its embedding (title + summary, normalized) and the ids of
its three most similar articles among all silver articles. The model is loaded
only when this export runs, so the rest of the pipeline does not need it.
"""

import csv
import json
import os

from src.build.embeddings import embed_texts
from src.build.semantic import build_corpus, top_similar
from src.config import bucket_paths
from src.db.connection import connect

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
    "top_similar_articles",
)

TOP_SIMILAR_COUNT = 3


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
            f"SELECT {', '.join(EXPORT_COLUMNS[:16])} "
            "FROM gold.v_ai_articles ORDER BY article_id"
        ).fetchall()
        ids, vectors = build_corpus(connection, embedder)
    finally:
        connection.close()

    position = {article_id: i for i, article_id in enumerate(ids)}
    neighbours = top_similar(ids, vectors, TOP_SIMILAR_COUNT) if ids else {}

    path = paths.gold / "ai_articles_enriched.csv"
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(EXPORT_COLUMNS)
        for row in rows:
            article_id = row[0]
            vector = vectors[position[article_id]].tolist()
            writer.writerow(
                [
                    *row,
                    json.dumps(vector),
                    json.dumps(neighbours[article_id]),
                ]
            )
    os.replace(temporary, path)
    return {"path": path, "rows": len(rows)}
