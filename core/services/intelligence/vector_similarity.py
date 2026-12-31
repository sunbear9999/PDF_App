"""True cosine similarity between a query and stored vectors.

The main vector collection uses Chroma's default L2 distance, and retrieval
turns that into a rank-only score (``1 / (1 + d)``). Thresholds the user sets
("0.70 similar") need a real cosine, so callers that filter by similarity read
the stored vectors and compute it here. Reads are batched; nothing is cached.
"""
from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Sequence

from core.services.intelligence.vector_fit import require_fit
from core.services.intelligence.vector_parts import item_id

BATCH = 64


def query_embedding(manager, text: str):
    """Embed a search query with the active model's query prefix, when the manager offers it.

    Raises ``IndexDoesNotFit`` when the project's stored vectors were made by another model."""
    require_fit(manager)
    method = getattr(manager, "get_query_embedding", None)
    if callable(method):
        vector = method(text)
        if isinstance(vector, (list, tuple)) and vector:
            return list(vector)
    return manager.get_embedding(text)


def cosine(first: Sequence[float], second: Sequence[float]) -> float:
    if first is None or second is None or len(first) != len(second) or not len(first):
        return 0.0
    dot = sum(float(a) * float(b) for a, b in zip(first, second))
    norm = math.sqrt(sum(float(a) * float(a) for a in first)) * math.sqrt(sum(float(b) * float(b) for b in second))
    return dot / norm if norm else 0.0


def stored_vectors(collection, ids: Iterable[str]) -> Dict[str, List[float]]:
    """Vectors stored under ``ids``; missing ids are simply absent."""
    wanted = [str(identity) for identity in dict.fromkeys(ids) if identity]
    found: Dict[str, List[float]] = {}
    for start in range(0, len(wanted), BATCH):
        try:
            response = collection.get(ids=wanted[start:start + BATCH], include=["embeddings"])
        except Exception:
            continue
        got_ids = list(response.get("ids") or []) if isinstance(response, dict) else []
        vectors = response.get("embeddings") if isinstance(response, dict) else None
        if vectors is None:
            continue
        for identity, vector in zip(got_ids, vectors):
            if vector is not None and len(vector):
                found[str(identity)] = [float(value) for value in vector]
    return found


def cosine_for_ids(collection, query_vector: Sequence[float], ids: Iterable[str]) -> Dict[str, float]:
    """Cosine of the query against each stored vector, by item; a long item counts by its best part."""
    scores: Dict[str, float] = {}
    for identity, vector in stored_vectors(collection, ids).items():
        item = item_id(identity)
        scores[item] = max(scores.get(item, -1.0), cosine(query_vector, vector))
    return scores


def stored_vector(collection, identity: str) -> Optional[List[float]]:
    return stored_vectors(collection, [identity]).get(str(identity))
