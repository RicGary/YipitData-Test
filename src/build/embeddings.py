"""Text embeddings shared by the AI export and the similarity search.

The model is all-MiniLM-L6-v2 through fastembed (ONNX runtime, no PyTorch). It is
imported lazily, so code that does not embed anything does not load it.
"""

EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def embedding_text(title, summary):
    return " ".join(part for part in (title, summary) if part)


def embed_texts(texts):
    """Return one embedding vector (list of floats) per text."""
    from fastembed import TextEmbedding

    model = TextEmbedding(model_name=EMBEDDING_MODEL)
    return [vector.tolist() for vector in model.embed(texts)]
