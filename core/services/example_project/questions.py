"""Questions asked of the example's index with a running embedding model, and what they found when it was made.

``vector_index.searches`` needs no model and shows that the stored numbers are read correctly. This shows the rest:
that the model on another system turns a question into numbers that fit them. ``questions.json`` holds both.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from core.backends.embedding_errors import EmbeddingError
from core.registries.embedding_profile_registry import profile_for
from core.services.example_project import vector_index
from core.services.example_project.bundle import CHROMA_SUFFIX, ExampleBundle, ExampleError, read_json, write_json

QUESTIONS = "questions.json"
COLLECTION = "pdf_workspace"
NEAREST = 5
LOOK_AMONG = 20         # equally close passages may change places
TOLERANCE = 0.02        # processors round differently; the distances themselves are between about 0.2 and 0.6
ENOUGH = 0.9


def ask(bundle: ExampleBundle, project: Path, embed: Callable[[str], list[float]] | None = None,
        record: bool = False) -> str:
    """Compare with the recorded results, or write new ones. Raises ``ExampleError`` when they do not agree."""
    path = bundle.folder / QUESTIONS
    try:
        entries = read_json(path)["questions"]
        texts = [str(entry["text"]) for entry in entries]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ExampleError(f"{QUESTIONS} cannot be read ({type(exc).__name__}).") from exc
    if not texts:
        raise ExampleError(f"{QUESTIONS} has no questions.")
    embed = embed or _with_ollama(bundle.embedding_model)
    prefixed = profile_for(bundle.embedding_model).query
    try:
        vectors = [embed(prefixed(text)) for text in texts]
    except EmbeddingError as exc:
        raise ExampleError(f"The questions could not be asked: {exc}") from exc
    found = _nearest(Path(f"{project}{CHROMA_SUFFIX}"), vectors)
    if record:
        for entry, rows in zip(entries, found):
            entry["found"] = [{"id": identity, "distance": round(distance, 4)} for identity, distance in rows[:NEAREST]]
        write_json(path, {"model": bundle.embedding_model, "questions": entries})
        return f"{len(texts)} questions recorded"
    share, missed = _agreement(entries, found)
    if share < ENOUGH:
        raise ExampleError(f"Questions asked here find other passages than when the example was made ({share:.0%} the "
                           f"same). First: {missed[0]}")
    return f"{len(texts)} questions find {share:.0%} of the recorded passages"


def _nearest(folder: Path, vectors: list[list[float]]) -> list[list[tuple[str, float]]]:
    with vector_index.opened_copy(folder) as client:
        collection = client.get_collection(COLLECTION)
        found = collection.query(query_embeddings=[list(map(float, vector)) for vector in vectors],
                                 n_results=min(LOOK_AMONG, collection.count()))
    return [list(zip(ids, map(float, distances))) for ids, distances in zip(found["ids"], found["distances"])]


def _agreement(entries: list[dict[str, Any]], found: list[list[tuple[str, float]]]) -> tuple[float, list[str]]:
    wanted, same, missed = 0, 0, []
    for entry, rows in zip(entries, found):
        now = dict(rows)
        for before in entry.get("found") or [{"id": "", "distance": 0.0}]:      # never recorded: nothing agrees
            wanted += 1
            if abs(now.get(before["id"], float("inf")) - before["distance"]) <= TOLERANCE:
                same += 1
            else:
                missed.append(entry["text"])
    return same / wanted, missed


def _with_ollama(model: str) -> Callable[[str], list[float]]:
    from core.llm_manager import OllamaProvider
    provider = OllamaProvider()
    provider.EMBEDDING_MODEL = model        # the example's model, whatever is chosen on this computer
    return provider.embed
