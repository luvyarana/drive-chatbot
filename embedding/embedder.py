"""Text to vectors with Ollama: in batches, and never twice for the same text."""
import hashlib

import httpx
import numpy as np

import config as C


class ModelError(Exception):
    """Ollama is not running, or the model is not installed."""


def call_ollama(path: str, body: dict, timeout=180) -> dict:
    try:
        r = httpx.post(f"{C.OLLAMA_URL}{path}", json=body, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPStatusError as e:
        raise ModelError(f"Ollama could not run {body['model']}. Install it with: ollama pull {body['model']}") from e
    except httpx.HTTPError as e:
        raise ModelError("Ollama is not answering. Start it and try again.") from e


def text_key(text: str) -> str:
    """The same text with the same model always has the same key."""
    return hashlib.sha256(f"{C.EMBED_MODEL}\n{text}".encode()).hexdigest()


def embed(texts: list[str]) -> np.ndarray:
    """One row per text, each with length 1, so a dot product is the cosine similarity."""
    rows = []
    for i in range(0, len(texts), C.EMBED_BATCH):
        body = {"model": C.EMBED_MODEL, "input": texts[i : i + C.EMBED_BATCH]}
        rows += call_ollama("/api/embed", body)["embeddings"]
    vectors = np.array(rows, dtype="float32")
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    lengths[lengths == 0] = 1
    return vectors / lengths


def embed_chunks(texts: list[str], cache) -> tuple[list[str], int]:
    """Embed only the texts that the cache doesn't have. Returns the keys and the number of new vectors."""
    texts = ["search_document: " + t for t in texts]  # nomic-embed-text was trained with these prefixes
    keys = [text_key(t) for t in texts]
    missing = {k: t for k, t in zip(keys, texts) if not cache.has_vector(k)}
    if missing:
        cache.save_vectors(list(missing), embed(list(missing.values())))
    return keys, len(missing)


def embed_question(question: str) -> np.ndarray:
    return embed(["search_query: " + question])[0]
