"""Does the project's search index fit the embedding model in use?

The recorded model name does not settle it: a project may come from another computer, and a model
can be updated under the same name. So before the first meaning search of a project, a few
stored passages are embedded again and compared with their stored vectors. An index that does not
fit raises :class:`IndexDoesNotFit`; its results would look right and mean nothing.
"""
from __future__ import annotations

from typing import List, Tuple

from core.registries.embedding_profile_registry import profile_for
from core.services.intelligence.embedding_identity import same_model

SAME_TEXT_COSINE = 0.95          # the same text and model give 1.00, also after rounding by another build
SAMPLES, LOOK_AT = 3, 12
SHORTEST, LONGEST = 40, 1000     # characters: enough to say something, never too long for a model
_CHECKED = "_index_fit_checked"


class IndexDoesNotFit(RuntimeError):
    """The stored vectors and the model in use do not belong together; the text says so to a user."""


def require_fit(manager) -> None:
    """Raise :class:`IndexDoesNotFit` for a foreign index. Checked once for each opened index and model."""
    collection, model = getattr(manager, "collection", None), _model(manager)
    if collection is None or not model:
        return
    checked = getattr(manager, _CHECKED, None)
    if isinstance(checked, tuple) and checked[0] is collection and checked[1] == model:
        return
    samples = _samples(collection, model)
    if not samples:                  # nothing indexed yet: look again at the next search
        return
    worst = _worst_match(manager, model, samples)
    if worst < SAME_TEXT_COSINE:
        raise IndexDoesNotFit(
            f"This project's search index does not match your copy of the embedding model {model} "
            f"(the same text compares at {worst:.2f} instead of 1.00).")
    setattr(manager, _CHECKED, (collection, model))


def _model(manager) -> str:
    getter = getattr(manager, "_embedding_model_name", None)
    value = getter() if callable(getter) else getattr(manager, "embedding_model", "")
    return value if isinstance(value, str) else ""


def _samples(collection, model: str) -> List[Tuple[str, List[float]]]:
    """[(text, stored vector)] from the beginning, middle and end of the index."""
    found = []
    try:
        count = int(collection.count())
        for step in range(SAMPLES):
            page = collection.get(limit=LOOK_AT, offset=max(0, count * step // SAMPLES),
                                  include=["documents", "metadatas", "embeddings"])
            for text, meta, vector in zip(page["documents"], page["metadatas"], page["embeddings"]):
                if (SHORTEST <= len(text or "") <= LONGEST and vector is not None and same_model((meta or {}).get("model_name"), model)
                        and not (meta or {}).get("parts")):
                    found.append((text, [float(value) for value in vector]))
                    break
    except Exception:                # an index that cannot be read is reported by the search itself
        return []
    return found


def _worst_match(manager, model: str, samples) -> float:
    """Passages indexed before task prefixes existed were embedded as they are; both ways count as fitting."""
    from core.services.intelligence.vector_similarity import cosine
    texts = [text for text, _vector in samples]
    prepared = [profile_for(model).document(text) for text in texts]
    fresh = manager.get_batch_embeddings(prepared + texts)
    if not fresh or len(fresh) != 2 * len(texts):
        raise RuntimeError("the embedding model returned no vectors")
    return min(max(cosine(stored, fresh[i]), cosine(stored, fresh[i + len(texts)]))
               for i, (_text, stored) in enumerate(samples))

