"""Facts about a project's search index, read from a copy: opening an index changes its files."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any


def describe(folder: Path) -> dict[str, Any]:
    """{"dimensions", "vectors"}; raises when the index cannot be read on this system."""
    import chromadb
    from chromadb.config import Settings
    with tempfile.TemporaryDirectory(prefix="papyrus-index-", ignore_cleanup_errors=True) as scratch:
        place = Path(scratch, "index")
        shutil.copytree(folder, place)
        client = chromadb.PersistentClient(path=str(place), settings=Settings(anonymized_telemetry=False))
        found = {"dimensions": 0, "vectors": 0}
        for collection in client.list_collections():
            collection = client.get_collection(getattr(collection, "name", collection))
            found["vectors"] += collection.count()
            first = collection.peek(1).get("embeddings")
            if first is not None and len(first):
                found["dimensions"] = len(first[0])
                collection.query(query_embeddings=[list(map(float, first[0]))], n_results=1)    # the search part works too
        return found
