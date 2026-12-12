import csv
import json
from pathlib import Path

from src.build.ai_export import EXPORT_COLUMNS, embedding_text, export_ai_articles
from src.build.bronze import EXPECTED_COLUMNS, load_articles
from src.build.gold import build_gold
from src.build.silver import build_silver
from src.config import Bucket, SAMPLES_DIR


def write_batch(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(EXPECTED_COLUMNS)
        writer.writerows(rows)


def fake_embedder(texts):
    return [[float(len(text)), 1.0, 0.5] for text in texts]


def build_bucket(tmp_path: Path, rows) -> Bucket:
    bucket = Bucket(tmp_path / "bucket").ensure()
    batch = bucket.inbox / "batch.csv"
    write_batch(
        batch,
        [
            [article_id, f"Title {article_id}", company, published, category,
             revenue, f"Summary {article_id}", f"https://example.com/{article_id}",
             "John", str(i)]
            for i, (article_id, category, company, published, revenue)
            in enumerate(rows, start=1)
        ],
    )
    load_articles(batch, bucket)
    meta = SAMPLES_DIR / "company_metadata.json"
    build_silver(bucket, metadata_path=meta)
    build_gold(bucket, metadata_path=meta)
    return bucket


def read_export(path: Path):
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return reader.fieldnames, list(reader)


def test_export_has_required_columns_and_embeddings(tmp_path: Path) -> None:
    bucket = build_bucket(
        tmp_path,
        [
            ("AI_B", "AI/ML", "Anthropic", "2023-01-01", "$100.0M"),
            ("AI_A", "AI/ML", "Anthropic", "2023-02-01", "$100.0M"),
            ("NOT_AI", "FinTech", "Stripe", "2023-01-01", "$100.0M"),
        ],
    )

    result = export_ai_articles(bucket, embedder=fake_embedder)

    assert result["path"] == bucket.gold / "ai_articles_enriched.csv"
    assert result["rows"] == 2
    header, rows = read_export(result["path"])
    assert tuple(header) == EXPORT_COLUMNS
    assert [row["article_id"] for row in rows] == ["AI_A", "AI_B"]
    assert rows[0]["arr_usd"] == "100000000"
    vector = json.loads(rows[0]["embedding"])
    assert len(vector) == 3


def test_embedding_text_uses_title_and_summary() -> None:
    assert embedding_text("Title", "Summary") == "Title Summary"
    assert embedding_text("Title", None) == "Title"


def test_export_without_matches_writes_header_only(tmp_path: Path) -> None:
    bucket = build_bucket(
        tmp_path,
        [("NOT_AI", "FinTech", "Stripe", "2023-01-01", "$100.0M")],
    )
    calls = []

    def recording_embedder(texts):
        calls.append(texts)
        return fake_embedder(texts)

    result = export_ai_articles(bucket, embedder=recording_embedder)

    assert result["rows"] == 0
    assert calls == []
    header, rows = read_export(result["path"])
    assert tuple(header) == EXPORT_COLUMNS
    assert rows == []
