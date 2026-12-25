"""Meaning search over library passages with the app's own embedding model.

Vectors sit in the library database next to their passage, so they are isolated from every
project index and from Chroma, whose client cache is reset whenever a project opens. A few
thousand passages are compared directly; that takes milliseconds. A vector's identity is the
model plus its task-prefix profile, so vectors of another model are never compared.
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from core.registries.embedding_profile_registry import profile_for
from core.services.intelligence.embedding_identity import validate_vectors
from core.services.methodology.files import Cancelled
from core.services.methodology.library import MethodologyLibrary, Progress, _quiet

BATCH = 16


class PassageVectors:
    def __init__(self, library: MethodologyLibrary, llm_manager: Any, prepared: Any = None) -> None:
        self.library, self.db, self.llm = library, library.db, llm_manager
        self.prepared = prepared            # vectors shipped for the included books
        self._lock = threading.Lock()
        self._cache: Tuple[Any, Any, Any] = (None, None, None)      # key, rowids, matrix

    def identity(self) -> str:
        """The current embedding model's identity, or "" when embeddings are unavailable."""
        if self.llm is None or not getattr(self.llm, "ai_enabled", False):
            return ""
        model = str(self.llm._embedding_model_name() or "").removesuffix(":latest")      # Ollama's default tag
        return f"{model}|{profile_for(model).digest()}" if model else ""

    def missing(self, source_ids: Optional[Sequence[str]] = None) -> int:
        """Passages of current documents without a vector for the current model (0 when unavailable)."""
        identity = self.identity()
        return sum(len(self.db.missing_vectors(v, identity)) for v in self._versions(source_ids)) if identity else 0

    def coverage(self) -> Dict[str, Dict[str, int]]:
        """Per version: body passages, and how many have a current vector."""
        rows = self.db.rows(
            "SELECT p.version_id, COUNT(*) AS total, SUM(EXISTS(SELECT 1 FROM vectors v WHERE v.passage=p.rowid AND "
            "v.identity=?)) AS done FROM passages p WHERE p.role='body' GROUP BY p.version_id", (self.identity(),))
        return {row["version_id"]: {"total": row["total"], "done": row["done"] or 0} for row in rows}

    def _versions(self, source_ids=None) -> List[str]:
        return [s["current_version"] for s in self.library.sources()
                if s["current_version"] and (source_ids is None or s["id"] in source_ids)]

    def build(self, source_ids: Optional[Sequence[str]] = None, *, progress: Progress = _quiet,
              cancelled: Callable[[], bool] = lambda: False) -> int:
        """Embed passages that need it. Finished batches are kept if this is stopped."""
        import numpy as np
        identity = self.identity()
        if not identity:
            raise ValueError("No embedding model is available. Choose one in AI Setup; keyword search still works.")
        if self.prepared is not None:
            try:
                self.prepared.complete(identity)
            except (ValueError, OSError):
                pass                            # damaged file: compute them like any other document
        work = [(version, row) for version in self._versions(source_ids)
                for row in self.db.missing_vectors(version, identity)]
        for start in range(0, len(work), BATCH):
            if cancelled():
                raise Cancelled()
            batch = work[start:start + BATCH]
            progress("Preparing meaning search", start, len(work))
            vectors = self.llm.get_document_embeddings([row["search_text"] for _version, row in batch])
            validate_vectors(vectors, len(batch))
            if self.identity() != identity:
                raise ValueError("The embedding model changed while indexing. Start it again.")
            matrix = _normalized(np.asarray(vectors, dtype=np.float32))
            for version in {v for v, _row in batch}:
                self.db.add_vectors(version, identity, [(row["rowid"], matrix[i].tobytes())
                                                        for i, (v, row) in enumerate(batch) if v == version])
        for version in self._versions(source_ids):
            self.db.drop_other_vectors(version, identity)
        self.release()
        return len(work)

    def search(self, queries: Sequence[str], version_ids: Sequence[str], limit: int) -> List[List[Tuple[int, float]]]:
        """Per query: (passage rowid, cosine) best first. Raises when the model cannot answer."""
        import numpy as np
        identity = self.identity()
        rowids, matrix = self._matrix(tuple(sorted(version_ids)), identity) if identity else ([], None)
        if matrix is None or not len(rowids):
            return []
        found = []
        for query in queries:
            vector = self.llm.get_query_embedding(query)
            if validate_vectors([vector], 1) != matrix.shape[1]:
                raise ValueError("The embedding model no longer matches the library's vectors.")
            scores = matrix @ _normalized(np.asarray([vector], dtype=np.float32))[0]
            best = np.argsort(-scores)[:limit]
            found.append([(int(rowids[i]), float(scores[i])) for i in best])
        return found

    def _matrix(self, version_ids, identity):
        import numpy as np
        count = self.db.row("SELECT COUNT(*) AS n, MAX(passage) AS m FROM vectors WHERE identity=?", (identity,))
        key = (version_ids, identity, count["n"], count["m"])
        with self._lock:
            if self._cache[0] == key:
                return self._cache[1], self._cache[2]
        rows = self.db.vectors(version_ids, identity)
        sizes = {len(r["vector"]) for r in rows}
        if len(sizes) != 1:
            return [], None
        matrix = np.frombuffer(b"".join(r["vector"] for r in rows), dtype=np.float32).reshape(len(rows), -1)
        rowids = [r["passage"] for r in rows]
        with self._lock:
            self._cache = (key, rowids, matrix)
        return rowids, matrix

    def memory_bytes(self) -> int:
        matrix = self._cache[2]
        return int(matrix.nbytes) if matrix is not None else 0

    def release(self, _level: Any = None) -> int:
        with self._lock:
            freed, self._cache = self.memory_bytes(), (None, None, None)
        return freed


def _normalized(matrix):
    import numpy as np
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.where(norms == 0, 1, norms)
