"""Facts about a project's search index, read from a copy: opening an index changes its files.

``describe`` is what the files hold; ``recipe`` is how the vectors in them were made. Together they say
whether another computer's model and another Papyrus can search the index as it is.
"""
from __future__ import annotations

import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


ROWS = 1000
PROBES, NEAREST = 12, 5
CLOSE = 0.001          # two distances that count as the same
SAME = 0.9             # index searches are approximate, so a neighbour or two may differ between systems


def recipe(model: str) -> dict[str, Any]:
    """The rules this Papyrus makes vectors by, and the exact copy of the model when Ollama is running here."""
    from core.backends.ollama_backend import installed_digest
    from core.registries.embedding_profile_registry import profile_for
    from core.services.ai.embedding_batches import SPLIT_VERSION
    profile = profile_for(model)
    return {"model": model, "digest": installed_digest(model), "document_prefix": profile.document_prefix,
            "query_prefix": profile.query_prefix, "lowercase": profile.lowercase, "split_version": SPLIT_VERSION}


def rewrite(folder: Path, places: dict[str, str]) -> None:
    """Make the index again from its own vectors, with each document (by id) at the place given in ``places``.

    By id, because a vector keeps the path its document had when it was indexed, even after a rename.
    Changing it in place would leave the old paths in its files. The vectors themselves are not touched."""
    from core.utils.file_ops import display_name
    content = _read(folder)
    shutil.rmtree(folder)
    client = _open(folder)
    for name, space, rows in content:
        collection = client.get_or_create_collection(name, metadata={"hnsw:space": space} if space else None)
        for start in range(0, len(rows["ids"]), ROWS):
            part = slice(start, start + ROWS)
            metadatas = [dict(meta or {}) for meta in rows["metadatas"][part]]
            for meta in metadatas:
                if meta.get("doc_id"):
                    meta["doc_id"] = places.get(meta.get("source_id"), display_name(meta["doc_id"]))
                    meta["doc_name"] = display_name(meta["doc_id"])
            collection.add(ids=rows["ids"][part], embeddings=rows["embeddings"][part], documents=rows["documents"][part],
                           metadatas=metadatas if any(metadatas) else None)
    _close(client)


def _read(folder: Path) -> list[tuple[str, str, dict[str, Any]]]:
    """[(collection, distance measure, its rows)]"""
    client = _open(folder)
    found = []
    for collection in client.list_collections():
        collection = client.get_collection(getattr(collection, "name", collection))
        found.append((collection.name, (collection.metadata or {}).get("hnsw:space"),
                      collection.get(include=["embeddings", "documents", "metadatas"])))
    _close(client)
    return found


def _open(folder: Path):
    import chromadb
    from chromadb.config import Settings
    return chromadb.PersistentClient(path=str(folder), settings=Settings(anonymized_telemetry=False))


def _close(client) -> None:
    """Chroma keeps an index open for the next caller, who would then read files that are gone."""
    client.clear_system_cache()


def describe(folder: Path) -> dict[str, Any]:
    """{"dimensions", "vectors", "distances", "made_by"}; raises when the index cannot be read on this system."""
    import chromadb
    with opened_copy(folder) as client:
        found = {"dimensions": 0, "vectors": 0, "distances": {}, "made_by": f"chromadb {chromadb.__version__}"}
        for collection in client.list_collections():
            collection = client.get_collection(getattr(collection, "name", collection))
            found["vectors"] += collection.count()
            found["distances"][collection.name] = str((collection.metadata or {}).get("hnsw:space") or "l2")
            first = collection.peek(1).get("embeddings")
            if first is not None and len(first):
                found["dimensions"] = len(first[0])
                collection.query(query_embeddings=[list(map(float, first[0]))], n_results=1)    # the search part works too
        return found


def searches(folder: Path, again: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """[{"collection", "id", "distances"}]: how close the best results are to a stored passage. ``again`` repeats earlier ones.

    Recorded when the example is built, so another system can show that it finds the same, without a model.
    Distances and not ids: a line repeated on every page has equally close twins, and any of them may come first."""
    with opened_copy(folder) as client:
        if again is None:
            sizes = {(found := client.get_collection(getattr(item, "name", item))).name: found.count()
                     for item in client.list_collections()}
            name = max(sizes, key=sizes.get, default="")
            if not sizes.get(name):
                return []
            ids = sorted(client.get_collection(name).get(include=[])["ids"])
            again = [{"collection": name, "id": identity} for identity in ids[::max(1, len(ids) // PROBES)][:PROBES]]
        found = []
        for probe in again:
            collection = client.get_collection(probe["collection"])
            vectors = collection.get(ids=[probe["id"]], include=["embeddings"])["embeddings"]
            distances = [] if not len(vectors) else collection.query(
                query_embeddings=[list(map(float, vectors[0]))], n_results=min(NEAREST, collection.count()))["distances"][0]
            found.append({"collection": probe["collection"], "id": probe["id"],
                          "distances": [round(float(distance), 4) for distance in distances]})
        return found


def agreement(folder: Path, recorded: list[dict[str, Any]]) -> float:
    """Share of the recorded results for which this system finds one just as close."""
    now = searches(folder, recorded)
    wanted = sum(len(probe["distances"]) for probe in recorded)
    same = sum(abs(before - after) <= CLOSE for old, new in zip(recorded, now)
               for before, after in zip(old["distances"], new["distances"]))
    return same / wanted if wanted else 1.0


@contextmanager
def opened_copy(folder: Path) -> Iterator[Any]:
    with tempfile.TemporaryDirectory(prefix="papyrus-index-", ignore_cleanup_errors=True) as scratch:
        place = Path(scratch, "index")
        shutil.copytree(folder, place)
        client = _open(place)
        try:
            yield client
        finally:
            _close(client)
