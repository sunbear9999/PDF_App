"""Why an embedding request failed, so that callers can react to it instead of losing the whole batch."""
from __future__ import annotations

import re

# Ollama: "the input length exceeds the context length". llama-server: "input is too large to
# process", "exceeds the available context size", "larger than the max context size".
_TOO_LONG = re.compile(r"(exceed|too large|too long|larger than).{0,80}?(context|process|batch|input|tokens?|size)"
                       r"|(input|prompt).{0,40}?(exceed|too large|too long)", re.I | re.S)


class EmbeddingError(RuntimeError):
    """The model answered, but not with usable vectors."""


class EmbeddingTextTooLong(EmbeddingError):
    """At least one text is longer than the model can read. It was refused, not shortened."""


class EmbeddingServerUnavailable(EmbeddingError):
    """No answer: the server is down, still loading, or timed out. Worth trying again."""


def refused(status: int, answer: str, server: str = "The model server") -> EmbeddingError:
    """The error for a response other than 200."""
    text = " ".join(str(answer or "").split())[:200]
    if _TOO_LONG.search(text):
        return EmbeddingTextTooLong(f"Embedding failed: {text}")
    kind = EmbeddingServerUnavailable if status in (429, 502, 503, 504) else EmbeddingError
    return kind(f"Embedding failed: {server} answered {status}: {text}")
