"""MethodologyLibrary: the app-wide set of research-methods documents.

Owns import, versions, passages and metadata. Documents live once in the library whatever
number of profiles use them (``profiles.py``). Everything here may read files or write the
library database: call it off the Qt thread.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from core.db.methodology_db import MethodologyDB
from core.services.methodology import chunker, document_reader as reading
from core.services.methodology.files import Cancelled, LibraryFiles

INDEX_VERSION = f"text1.chunk{chunker.CHUNK_VERSION}.epub{reading.epub_text.VERSION}"
READY, INDEXING, NEEDS_OCR, FAILED, MISSING = "ready", "indexing", "needs_ocr", "failed", "missing"
EDITABLE = ("title", "authors", "publisher", "published", "source_url", "licence", "licence_url", "attribution",
            "description")
Progress = Callable[[str, int, int], None]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def version_id_for(checksum: str) -> str:
    """The same file is the same version on every computer, so citations survive export and re-import."""
    return f"mv:{checksum[:24]}"


def _quiet(_message: str, _current: int = 0, _total: int = 0) -> None:
    return None


class MethodologyLibrary:
    def __init__(self, folder: str, reader: reading.DocumentReader) -> None:
        self.folder = folder
        self.db = MethodologyDB(os.path.join(folder, "library.db"))
        self.files = LibraryFiles(os.path.join(folder, "files"))
        self.reader = reader

    # ------------------------------------------------------------- reads
    def sources(self, include_removed: bool = False) -> List[Dict[str, Any]]:
        where = "" if include_removed else "WHERE s.removed=0"
        rows = self.db.rows(
            f"SELECT s.*, v.number, v.checksum, v.file_name, v.source_type, v.size, v.status, v.error, "
            f"v.index_version, v.passage_count, (SELECT COUNT(*) FROM profile_sources p WHERE p.source_id=s.id) AS "
            f"profile_count FROM sources s LEFT JOIN versions v ON v.id=s.current_version {where} "
            f"ORDER BY s.title COLLATE NOCASE")
        return [self._decorate(row) for row in rows]

    def source(self, source_id: str) -> Optional[Dict[str, Any]]:
        return next((s for s in self.sources(include_removed=True) if s["id"] == source_id), None)

    def _decorate(self, row: Dict[str, Any]) -> Dict[str, Any]:
        row["metadata"] = json.loads(row["metadata"] or "{}")
        row["removed"] = bool(row["removed"])
        row["path"] = self.files.path(row.get("file_name") or "")
        if not row["removed"] and row.get("status") == READY and not os.path.isfile(row["path"]):
            row["status"], row["error"] = MISSING, "The library's copy of this file is gone. Attach it again."
        if row.get("status") is None:
            row["status"] = MISSING
            row["error"] = "Only this document's details were imported. Attach the file to use it."
        return row

    def versions(self, source_id: str) -> List[Dict[str, Any]]:
        return self.db.rows("SELECT * FROM versions WHERE source_id=? ORDER BY number DESC", (source_id,))

    def version(self, version_id: str) -> Optional[Dict[str, Any]]:
        return self.db.row("SELECT * FROM versions WHERE id=?", (version_id,))

    def passage(self, passage_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.row("SELECT rowid FROM passages WHERE id=?", (passage_id,))
        return self.db.passages([row["rowid"]]).get(row["rowid"]) if row else None

    def by_checksum(self, checksum: str) -> Optional[Dict[str, Any]]:
        row = self.db.row("SELECT source_id FROM versions WHERE checksum=?", (checksum,))
        return self.source(row["source_id"]) if row else None

    # ------------------------------------------------------------ import
    def import_document(self, path: str, metadata: Optional[Dict[str, Any]] = None, *, source_id: str = "",
                        origin: str = "user", progress: Progress = _quiet,
                        cancelled: Callable[[], bool] = lambda: False) -> Dict[str, Any]:
        """Copy a document in and index it. An identical file is never stored twice.

        Raises ``DocumentProblem`` with a message for the user when the file cannot be used;
        a scanned PDF is kept with status ``needs_ocr``. A cancelled import leaves nothing."""
        source_type = self.reader.source_type(path)
        progress("Copying into the library", 0, 0)
        checksum = self.files.checksum(path, cancelled)
        known = self.by_checksum(checksum)
        if known and not known["removed"] and known["status"] in {READY, NEEDS_OCR}:
            return {"source_id": known["id"], "duplicate": True, "status": known["status"], "title": known["title"]}
        details = reading.describe(path, source_type)
        details.update({k: v for k, v in (metadata or {}).items() if v not in (None, "", [])})
        details.setdefault("original_name", os.path.basename(path))
        target = known["id"] if known else (source_id or f"ms:{uuid.uuid4().hex}")
        existed = self.source(target)
        if existed:                                  # restoring a known document keeps what was recorded about it
            details = {**details, **existed["metadata"], **(metadata or {})}
        details.pop("expected_checksum", None)
        file_name = self.files.adopt(path, checksum, details["original_name"])
        try:
            status = self._add_version(target, details, origin, checksum, file_name, source_type, progress, cancelled)
        except BaseException:
            self._undo_import(target, existed, version_id_for(checksum), file_name)
            raise
        return {"source_id": target, "duplicate": False, "status": status, "title": details["title"]}

    def _add_version(self, source_id, details, origin, checksum, file_name, source_type, progress, cancelled) -> str:
        version_id = version_id_for(checksum)
        records, status, error = self._read(self.files.path(file_name), source_type, version_id, progress, cancelled)
        with self.db.transaction():
            existing = self.db.row("SELECT created_at, origin FROM sources WHERE id=?", (source_id,)) or {}
            number = (self.db.row("SELECT MAX(number) AS n FROM versions WHERE source_id=? AND id<>?",
                                  (source_id, version_id)) or {}).get("n") or 0
            self.db.upsert("sources", {
                "id": source_id, "title": details["title"], "metadata": json.dumps(details, ensure_ascii=False),
                "origin": existing.get("origin") or origin, "current_version": version_id, "removed": 0,
                "created_at": existing.get("created_at") or now(), "modified_at": now()})
            self.db.upsert("versions", {
                "id": version_id, "source_id": source_id, "number": number + 1, "checksum": checksum,
                "file_name": file_name, "source_type": source_type, "size": os.path.getsize(self.files.path(file_name)),
                "status": status, "error": error, "index_version": INDEX_VERSION, "blocks_hash": _hash(records),
                "passage_count": 0, "created_at": now()})
            self._store(version_id, records)
        return status

    def _read(self, path, source_type, version_id, progress, cancelled):
        progress("Reading the text", 0, 0)
        try:
            records, _size = reading.read_and_locate(self.reader, path, source_type, version_id, cancelled)
        except reading.DocumentProblem as problem:
            if problem.status != NEEDS_OCR:
                raise
            return [], NEEDS_OCR, str(problem)
        if cancelled():
            raise Cancelled()
        progress("Splitting into passages", 0, 0)
        return records, READY, ""

    def _store(self, version_id: str, records: List[Dict[str, Any]]) -> None:
        count = self.db.store_content(version_id, (json.dumps(r, ensure_ascii=False) for r in records),
                                      chunker.passages(records, version_id))
        self.db.run("UPDATE versions SET passage_count=? WHERE id=?", (count, version_id))

    def _undo_import(self, source_id, existed, version_id, file_name) -> None:
        if not self.db.row("SELECT 1 AS x FROM versions WHERE id=?", (version_id,)):
            in_use = self.db.row("SELECT 1 AS x FROM versions WHERE file_name=?", (file_name,))
            if not in_use:
                self.files.remove(file_name)
        if existed is None:
            self.db.run("DELETE FROM sources WHERE id=? AND current_version IS NULL", (source_id,))

    def register_file(self, path: str, details: Dict[str, Any], source_id: str, origin: str = "user") -> str:
        """Take a file in without reading it; ``index_pending`` does that later. Used by pack import,
        where many documents must be added in one step that can be undone."""
        source_type = self.reader.source_type(details.get("original_name") or path)
        checksum = self.files.checksum(path)
        file_name = self.files.adopt(path, checksum, details.get("original_name") or path)
        existing = self.db.row("SELECT created_at FROM sources WHERE id=?", (source_id,)) or {}
        last = self.db.row("SELECT MAX(number) AS n FROM versions WHERE source_id=?", (source_id,))["n"] or 0
        with self.db.transaction():
            self.db.upsert("sources", {
                "id": source_id, "title": details["title"], "metadata": json.dumps(details, ensure_ascii=False),
                "origin": origin, "current_version": version_id_for(checksum), "removed": 0,
                "created_at": existing.get("created_at") or now(), "modified_at": now()})
            self.db.upsert("versions", {
                "id": version_id_for(checksum), "source_id": source_id, "number": last + 1, "checksum": checksum,
                "file_name": file_name, "source_type": source_type, "size": os.path.getsize(self.files.path(file_name)),
                "status": INDEXING, "error": "", "index_version": "", "blocks_hash": "", "passage_count": 0,
                "created_at": now()})
        return file_name

    def index_pending(self, *, progress: Progress = _quiet, cancelled: Callable[[], bool] = lambda: False) -> List[str]:
        """Read documents that were registered but not indexed, and those an older version indexed."""
        waiting = [s["id"] for s in self.sources() if s["status"] == INDEXING] + self.stale_sources()
        done = []
        for number, source_id in enumerate(waiting, 1):
            title = self.source(source_id)["title"]
            try:
                self.reindex(source_id, cancelled=cancelled, progress=lambda message, *_: progress(
                    f"{message}: {title}", number, len(waiting)))
                done.append(source_id)
            except reading.DocumentProblem as problem:
                self.db.run("UPDATE versions SET status=?, error=? WHERE id=(SELECT current_version FROM sources WHERE id=?)",
                            (FAILED, str(problem), source_id))
        return done

    # ----------------------------------------------------------- changes
    def replace_document(self, source_id: str, path: str, *, progress: Progress = _quiet,
                         cancelled: Callable[[], bool] = lambda: False) -> Dict[str, Any]:
        """Give a document a new file. The old version stays, so earlier citations still open it."""
        source = self._require(source_id)
        source_type = self.reader.source_type(path)
        checksum = self.files.checksum(path, cancelled)
        other = self.by_checksum(checksum)
        if other and other["id"] != source_id:
            raise ValueError(f"That file is already in the library as “{other['title']}”.")
        if source["checksum"] == checksum and source["status"] == READY:
            return {"source_id": source_id, "duplicate": True, "status": READY, "title": source["title"]}
        details = {**source["metadata"], "original_name": os.path.basename(path)}
        expected = details.pop("expected_checksum", "")
        file_name = self.files.adopt(path, checksum, os.path.basename(path))
        try:
            status = self._add_version(source_id, details, source["origin"], checksum, file_name, source_type,
                                       progress, cancelled)
        except BaseException:
            self._undo_import(source_id, source, version_id_for(checksum), file_name)
            raise
        return {"source_id": source_id, "duplicate": False, "status": status, "title": source["title"],
                "different_file": bool(expected and expected != checksum)}

    def reindex(self, source_id: str, *, progress: Progress = _quiet,
                cancelled: Callable[[], bool] = lambda: False) -> Dict[str, Any]:
        source = self._require(source_id)
        version = self.version(source["current_version"] or "")
        if version is None or not os.path.isfile(self.files.path(version["file_name"])):
            raise reading.DocumentProblem(MISSING, "The library's copy of this document is missing. Attach the file again.")
        if self.files.checksum(self.files.path(version["file_name"]), cancelled) != version["checksum"]:
            raise reading.DocumentProblem("corrupt", "The library's copy of this document has changed on disk. Replace it.")
        records, status, error = self._read(self.files.path(version["file_name"]), version["source_type"],
                                            version["id"], progress, cancelled)
        with self.db.transaction():
            self._store(version["id"], records)
            self.db.run("UPDATE versions SET status=?, error=?, index_version=?, blocks_hash=? WHERE id=?",
                        (status, error, INDEX_VERSION, _hash(records), version["id"]))
        return {"source_id": source_id, "status": status, "title": source["title"]}

    def stale_sources(self) -> List[str]:
        """Documents whose passages were made by an older reader or chunker."""
        return [s["id"] for s in self.sources() if s["status"] == READY and s["index_version"] != INDEX_VERSION]

    def update_metadata(self, source_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
        source = self._require(source_id)
        if source["origin"] == "bundled":
            raise ValueError("Details of the included books are fixed, because their licences require the attribution.")
        changed = {key: values[key] for key in EDITABLE if key in values}
        if "title" in changed and not str(changed["title"]).strip():
            raise ValueError("A document needs a title.")
        details = {**source["metadata"], **changed}
        self.db.run("UPDATE sources SET title=?, metadata=?, modified_at=? WHERE id=?",
                    (str(details["title"]).strip(), json.dumps(details, ensure_ascii=False), now(), source_id))
        return self.source(source_id)

    def remove_document(self, source_id: str) -> None:
        """Delete the files and text. The title stays on record so old citations can say what is gone."""
        self._require(source_id)
        names = [v["file_name"] for v in self.versions(source_id)]
        with self.db.transaction():
            for version in self.versions(source_id):
                self.db.clear_content(version["id"])
            self.db.run("DELETE FROM profile_sources WHERE source_id=?", (source_id,))
            self.db.run("UPDATE sources SET removed=1, modified_at=? WHERE id=?", (now(), source_id))
        for name in names:
            self.files.remove(name)

    def add_details_only(self, source_id: str, details: Dict[str, Any], checksum: str = "") -> str:
        """A document known only by its description (a metadata-only pack); the file is attached later."""
        record = {**details, "expected_checksum": checksum}
        existing = self.db.row("SELECT created_at FROM sources WHERE id=?", (source_id,)) or {}
        self.db.upsert("sources", {
            "id": source_id, "title": details.get("title") or "Untitled",
            "metadata": json.dumps(record, ensure_ascii=False), "origin": "user", "current_version": None,
            "removed": 0, "created_at": existing.get("created_at") or now(), "modified_at": now()})
        return source_id

    def _known_files(self) -> set:
        rows = self.db.rows("SELECT v.file_name FROM versions v JOIN sources s ON s.id=v.source_id WHERE s.removed=0")
        return {row["file_name"] for row in rows}

    def has_leftovers(self) -> bool:
        return bool(self.files.leftovers(self._known_files()))

    def sweep(self) -> None:
        """Delete copies nothing refers to: interrupted imports, and files that were open when removed."""
        with self.db.transaction():                  # a pack import adds file and record under this same lock
            for name in self.files.leftovers(self._known_files()):
                self.files.remove(name)

    def _require(self, source_id: str) -> Dict[str, Any]:
        source = self.source(source_id)
        if source is None or source["removed"]:
            raise ValueError("That document is no longer in the library.")
        return source


def _hash(records: List[Dict[str, Any]]) -> str:
    import hashlib
    digest = hashlib.sha256()
    for record in records:
        digest.update(f"{record['block_id']}\x1f{record['text']}\x1e".encode("utf-8"))
    return digest.hexdigest()
