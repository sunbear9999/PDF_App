"""Meaning search for the included books, computed before release and shipped with Papyrus.

``assets/methodology/meaning_index.npz`` holds one vector per passage, found by passage id. Those
ids depend only on the file and its text, so they are the same on every computer. The manifest
says which model, books and passage version the file belongs to; for anything else it is ignored
and the user prepares meaning search as before. Rebuild with ``tools/methodology/build_meaning_index.py``.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List

from core.services.methodology.library import INDEX_VERSION, READY, MethodologyLibrary

INDEX_FILE = "meaning_index.npz"


class PreparedIndex:
    def __init__(self, folder: str, details: Dict[str, Any], library: MethodologyLibrary) -> None:
        self.folder, self.library, self.db = folder, library, library.db
        self.details = details if details.get("index_version") == INDEX_VERSION else {}

    @property
    def identity(self) -> str:
        """The embedding model the vectors were made with."""
        return str(self.details.get("identity") or "")

    def _versions(self) -> List[str]:
        known = set(self.details.get("versions") or [])
        return [s["current_version"] for s in self.library.sources()
                if s["current_version"] in known and s["status"] == READY]

    def pending(self) -> List[str]:
        """Included books without vectors of any model. A user's own choice of model is left alone."""
        return [v for v in self._versions()
                if not self.db.row("SELECT 1 AS x FROM vectors WHERE version_id=? LIMIT 1", (v,))]

    def install(self) -> int:
        """Add the shipped vectors to the books that have none."""
        return self._add(self.pending())

    def complete(self, identity: str) -> int:
        """Fill gaps for the current model, if it is the shipped one, instead of computing them."""
        if not identity or identity != self.identity:
            return 0
        return self._add([v for v in self._versions() if self.db.missing_vectors(v, identity)])

    def _add(self, versions: List[str]) -> int:
        if not versions:
            return 0
        vectors, added = self._read(), 0
        for version in versions:
            rows = self.db.rows("SELECT rowid, id FROM passages WHERE version_id=? AND role='body'", (version,))
            items = [(row["rowid"], vectors[row["id"]].tobytes()) for row in rows if row["id"] in vectors]
            self.db.add_vectors(version, self.identity, items)
            added += len(items)
        return added

    def _read(self) -> Dict[str, Any]:
        import numpy as np
        path = os.path.join(self.folder, INDEX_FILE)
        if not os.path.isfile(path) or self.library.files.checksum(path) != self.details.get("sha256"):
            raise ValueError("the included meaning-search index is missing or damaged; keyword search works")
        with np.load(path, allow_pickle=False) as data:
            ids, matrix = data["ids"], data["vectors"].astype(np.float32)
        matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
        return dict(zip(ids.tolist(), matrix))


__all__ = ["INDEX_FILE", "PreparedIndex"]
