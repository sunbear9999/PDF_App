"""In-memory stand-ins for a Chroma collection and an embedding model (tests only)."""
import math
import threading
import re
import sqlite3

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord


def letters_vector(text):
    """Deterministic 'meaning': word counts over hashed buckets, after the profile's prefix."""
    text = re.sub(r"^search_(document|query): ", "", text or "")
    vector = [0.0] * 32
    for word in re.findall(r"[a-z]+", text.lower()):
        vector[sum(map(ord, word)) % 32] += 1.0
    return vector or [1.0] + [0.0] * 31


class FakeCollection:
    def __init__(self):
        self.rows = {}

    def upsert(self, ids, embeddings, documents=None, metadatas=None):
        for i, identity in enumerate(ids):
            self.rows[identity] = {"vector": list(embeddings[i]), "document": (documents or [""] * len(ids))[i],
                                   "metadata": dict((metadatas or [{}] * len(ids))[i])}

    def delete(self, ids):
        for identity in ids:
            self.rows.pop(identity, None)

    def count(self):
        return len(self.rows)

    def get(self, ids=None, where=None, include=(), limit=None, offset=0):
        found = [i for i in (self.rows if ids is None else ids) if i in self.rows
                 and (not where or _matches(self.rows[i]["metadata"], where))][offset:None if limit is None else offset + limit]
        out = {"ids": found}
        if "embeddings" in include:
            out["embeddings"] = [self.rows[i]["vector"] for i in found]
        if "documents" in include:
            out["documents"] = [self.rows[i]["document"] for i in found]
        if "metadatas" in include:
            out["metadatas"] = [dict(self.rows[i]["metadata"]) for i in found]
        return out

    def query(self, query_embeddings, n_results, where=None, include=()):
        query = query_embeddings[0]
        scored = []
        for identity, row in self.rows.items():
            if where and not _matches(row["metadata"], where):
                continue
            scored.append((1.0 - _cosine(query, row["vector"]), identity))
        scored.sort()
        scored = scored[:n_results]
        return {"ids": [[i for _, i in scored]], "distances": [[d for d, _ in scored]],
                "metadatas": [[self.rows[i]["metadata"] for _, i in scored]],
                "documents": [[self.rows[i]["document"] for _, i in scored]]}


def _matches(meta, where):
    if "$and" in where:
        return all(_matches(meta, part) for part in where["$and"])
    for field, condition in where.items():
        if isinstance(condition, dict) and "$in" in condition:
            if meta.get(field) not in condition["$in"]:
                return False
        elif isinstance(condition, dict) and "$gt" in condition:
            if not (meta.get(field) or 0) > condition["$gt"]:
                return False
        elif meta.get(field) != condition:
            return False
    return True


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


class FakeLLM:
    ai_enabled = True
    embedding_model = "nomic-embed-text"

    def __init__(self):
        self.entity_collection = FakeCollection()
        self.collection = FakeCollection()
        self.embedded = []

    def get_batch_embeddings(self, texts):
        self.embedded.extend(texts)
        return [letters_vector(t) for t in texts]

    def get_embedding(self, text):
        return letters_vector(text)

    def get_query_embedding(self, text):
        return letters_vector("search_query: " + text.lower())


class Project:
    def __init__(self, sources=("s1",)):
        self._conn = sqlite3.connect(":memory:", check_same_thread=False)   # runners read off the Qt thread
        self.db_intelligence = IntelligenceDB(self)
        self.db_intelligence.init_tables()
        self.project_filepath = "/tmp/project.papyrus"
        self.sources = [{"id": s, "path": f"/tmp/{s}.pdf", "title": f"{s}.pdf", "source_type": "pdf"} for s in sources]
        self.meta = {}
        self.db_lock = threading.RLock()
        self.bus = None

    def list_sources(self, include_removed=False):
        return self.sources

    def get_metadata(self, key, default=None):
        return self.meta.get(key, default)

    def set_metadata(self, key, value):
        self.meta[key] = value


def add_entity(pm, identity, name, entity_type="PERSON", mentions=3, aliases=(), sources=("s1",), **fields):
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id=identity, source_id=None, artifact_type="entity", storage_ref_type="entity_resolution",
        storage_ref_id=f"{entity_type}|{name.lower()}", exact_text=name, normalized_text=name.lower(),
        normalized_key=name.lower(), metadata={"entity_type": entity_type, "mention_count": mentions,
                                               "aliases": list(aliases), "source_ids": list(sources),
                                               "source_count": len(sources)}, **fields))
