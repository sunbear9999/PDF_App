"""The second llama.cpp server, which only makes vectors. The server itself is simulated."""
from types import SimpleNamespace

import pytest

from core.backends import llamacpp_embeddings as module
from core.backends.embedding_errors import EmbeddingTextTooLong
from core.backends.llamacpp_embeddings import EmbeddingServer


@pytest.fixture
def server(monkeypatch):
    process = SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda timeout: 0)
    monkeypatch.setattr(module.subprocess, "popen", lambda *a, **k: process)
    monkeypatch.setattr(module.requests, "get", lambda *a, **k: SimpleNamespace(status_code=200))
    return EmbeddingServer(lambda: "/x/llama-server", lambda: "/x/nomic-embed.gguf")


def _answers(monkeypatch, refuse_over=None):
    sizes = []

    def post(_url, json, timeout):
        texts = json["input"]
        sizes.append([len(text) for text in texts])
        if refuse_over and any(len(text) > refuse_over for text in texts):
            return SimpleNamespace(status_code=500, text="input is too large to process")
        rows = [{"index": i, "embedding": [float(len(text))]} for i, text in enumerate(texts)]
        return SimpleNamespace(status_code=200, text="", json=lambda: {"data": rows[::-1]})
    monkeypatch.setattr(module.requests, "post", post)
    return sizes


def test_vectors_come_back_in_the_order_of_the_texts(server, monkeypatch):
    sizes = _answers(monkeypatch)
    assert server.embed_batch(["a" * n for n in range(1, 40)]) == [[float(n)] for n in range(1, 40)]
    assert max(len(batch) for batch in sizes) == module.BATCH


def test_a_text_that_is_too_long_is_refused_and_never_shortened(server, monkeypatch):
    sizes = _answers(monkeypatch, refuse_over=1000)
    with pytest.raises(EmbeddingTextTooLong):
        server.embed_batch(["a" * 50, "b" * 1500])
    assert sizes == [[50, 1500]]


def test_a_missing_model_is_said_plainly():
    server = EmbeddingServer(lambda: "/x/llama-server", lambda: "")
    assert not server.available()
    with pytest.raises(RuntimeError, match="no embedding model is installed"):
        server.embed_batch(["text"])
