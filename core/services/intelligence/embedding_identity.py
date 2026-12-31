"""Reusable vector identity includes both content and retrieval metadata."""
import hashlib
import json
import math

from core.registries.embedding_profile_registry import profile_for


def embedding_text(row) -> str:
    """The text a row is embedded as: a bibliography entry by its title, everything else by its text."""
    if row.get("artifact_type") == "citation_entry":
        title = str((row.get("metadata") or {}).get("title") or "").strip()
        if title:
            return title
    return str(row.get("exact_text") or "")


VECTOR_CURRENT, VECTOR_LEGACY, VECTOR_STALE = "current", "legacy", "stale"


def model_spellings(name) -> tuple:
    """"nomic-embed-text" and "nomic-embed-text:latest" are one model (Ollama's default tag). Projects
    record either, so stored names are compared through these two helpers and never with ``==``."""
    base = str(name or "").strip().removesuffix(":latest")
    return (base, base if not base or ":" in base else f"{base}:latest")


def same_model(first, second) -> bool:
    return model_spellings(first) == model_spellings(second)


def embedding_input_hash(model_name, row, *, with_profile: bool = True):
    payload = {"model": str(model_name), "text": embedding_text(row),
               "metadata": row.get("metadata") or {}, "locator": row.get("locator") or {},
               "section_path": row.get("section_path") or []}
    profile = profile_for(model_name).digest() if with_profile else ""
    if profile:      # models without task prefixes keep their existing vector identity
        payload["profile"] = profile
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def vector_state(ledger, row) -> str:
    """Whether a stored vector still stands for ``row``.

    ``current``: made from this text with the model's task prefixes. ``legacy``:
    made from this same text before prefixes existed (Embeddings < 2.0): usable
    for rank fusion, but its cosines are not on the calibrated scale. ``stale``:
    the text or its identity changed, or the vector is incomplete."""
    if not ledger:
        return VECTOR_CURRENT            # vectors indexed before the ledger existed
    if ledger.get("status") != "complete" or not row:
        return VECTOR_STALE
    model, stored = ledger.get("model_name"), ledger.get("input_hash")
    if stored == embedding_input_hash(model, row):
        return VECTOR_CURRENT
    if profile_for(model).digest() and stored == embedding_input_hash(model, row, with_profile=False):
        return VECTOR_LEGACY
    return VECTOR_STALE


def validate_vectors(vectors, expected_count):
    if not vectors or len(vectors) != expected_count:
        raise ValueError("Embedding response omitted vectors; rerun Embeddings after checking the selected model.")
    dimensions = {len(vector) for vector in vectors if vector is not None}
    if len(dimensions) != 1 or 0 in dimensions or len(dimensions) == 0:
        raise ValueError("Embedding model returned inconsistent or empty vector dimensions.")
    for vector in vectors:
        if vector is None or any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in vector):
            raise ValueError("Embedding model returned a missing or non-finite vector.")
    return next(iter(dimensions))
