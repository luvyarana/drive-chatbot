import hashlib
import re

import numpy as np
import pytest

from embedding import embedder
from search.store import Store


def fake_embed(texts):
    """Vectors from words, so the tests need no model."""
    out = np.zeros((len(texts), 256), dtype="float32")
    for row, text in zip(out, texts):
        for w in re.findall(r"[a-z0-9]+", text.lower()):
            row[int(hashlib.md5(w.encode()).hexdigest(), 16) % 256] += 1
    return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "store.db")


@pytest.fixture(autouse=True)
def model(monkeypatch):
    """Counts how many texts are really embedded."""
    calls = []

    def embed(texts):
        calls.extend(texts)
        return fake_embed(texts)

    monkeypatch.setattr(embedder, "embed", embed)
    return calls
