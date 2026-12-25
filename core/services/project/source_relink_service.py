"""Find a project's documents again after the project or the documents were moved.

On opening a project (background thread):

1. Files the project owns (``<project>_assets``) and files in the same place relative to the
   project are reconnected without asking, but only when it is certain they are the same files.
2. Anything else is reported once, with a "Locate files" button. The user picks a folder, sees
   what was found and why it matches, and decides.

The project is copied to ``<project>.before-relink.bak`` before the first change.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from core.events.domains.document_events import DocumentEvent, DocumentEventPayload
from core.events.domains.project_events import ProjectEvent
from core.services._shared.qt_tasks import MainThreadCaller, SerialTaskQueue
from core.services.notifications import NotificationAction, notify
from core.utils.file_hash import file_sha256
from core.utils.file_ops import atomic_replace, canonical_source_path, display_name, pure_path, same_path_key

LOCATE_ACTION = "project.locate_missing"
MISSING_KEY = "project.missing_sources"
FOLDER_KEY = "project_folder"          # metadata: where the project was when every file was present
BACKUP_SUFFIX = ".before-relink.bak"
MAX_FILES_SEARCHED = 200_000
MAX_SUFFIX_PARTS = 6
SAME, DIFFERENT, UNKNOWN = "same", "different", "unknown"


@dataclass(frozen=True)
class Proposal:
    """One missing document and a file that may be it."""
    old_path: str
    new_path: str
    match: str            # SAME (contents identical), DIFFERENT or UNKNOWN (never recorded)


class SourceRelinkService:
    """Reads and writes the project only under ``ProjectManager.db_lock``; disk work happens outside it."""

    allow_without_project = True
    manages_project_locks = True
    cancellable_operations = ("search",)

    def __init__(self, project_manager: Any, bus: Any) -> None:
        self.project_manager = project_manager
        self._bus = bus
        self._tasks, self._ui = SerialTaskQueue(), MainThreadCaller()
        self._write = threading.Lock()
        bus.project_loaded.connect(self._on_loaded)

    @property
    def db(self) -> Any:
        return self.project_manager.db_docs

    def _on_loaded(self, event: Any = None, *_args) -> None:
        if event in (None, ProjectEvent.LOADED):
            self._tasks.submit(self.check_project)

    def shutdown(self) -> None:
        self._tasks.finish()

    # ------------------------------------------------------------ reading

    def missing(self) -> List[Dict[str, Any]]:
        """Documents whose file is not where the project expects it."""
        with self.project_manager.db_lock:
            sources = self.project_manager.list_sources()
        return [{"path": s["path"], "name": display_name(s["path"]), "source_id": s["id"]}
                for s in sources if s.get("path") and not os.path.exists(s["path"])]

    def _known_hashes(self, path: str) -> set:
        """Checksums recorded for a document while its file was present."""
        with self.project_manager.db_lock:
            conn, record = self.project_manager._conn, self.project_manager.get_source_record_by_path(path)
            if conn is None or record is None:
                return set()
            entity = self.project_manager.get_source_entity_by_path(path)
            ids = [record["id"], entity.id if entity else record["id"]]
            hashes = {str(record["metadata"].get("sha256") or "")}
            for sql, args in (
                ("SELECT content_hash FROM intelligence_source_revisions WHERE source_id IN (?, ?)", ids),
                ("SELECT json_extract(result_json, '$.source_hash') FROM extraction_results "
                 "WHERE doc_id = ? AND extractor_name = 'block_source_snapshot'", [record["path"]])):
                try:
                    hashes.update(str(row[0] or "") for row in conn.execute(sql, args).fetchall())
                except sqlite3.Error:
                    continue            # an older project without that table
        return hashes - {""}

    def compare(self, old_path: str, candidate: str) -> str:
        known = self._known_hashes(old_path)
        if not known:
            return UNKNOWN
        try:
            return SAME if file_sha256(candidate) in known else DIFFERENT
        except OSError:
            return UNKNOWN

    # ------------------------------------------------------------ finding

    def _expected_places(self, old_path: str, project_file: str, old_folder: str) -> Iterable[Tuple[str, bool]]:
        """(candidate, project-owned?) for a document, most specific first."""
        parts, folder = pure_path(old_path).parts, Path(project_file).parent
        for index, part in enumerate(parts[:-1]):
            if part.endswith(".pdfproj_assets"):
                yield str(Path(f"{project_file}_assets", *parts[index + 1:])), True
        if old_folder and type(pure_path(old_folder)) is type(pure_path(old_path)):
            relative = os.path.relpath("/" + "/".join(parts[1:]), "/" + "/".join(pure_path(old_folder).parts[1:]))
            if pure_path(old_folder).drive.casefold() == pure_path(old_path).drive.casefold():
                yield os.path.normpath(folder / relative), False
        for count in range(min(MAX_SUFFIX_PARTS, len(parts) - 1), 0, -1):
            yield str(Path(folder, *parts[-count:])), False

    def check_project(self) -> Dict[str, int]:
        """Reconnect what is certain, then say what is still missing."""
        pm = self.project_manager
        with pm.db_lock:
            conn, project = pm._conn, pm.project_filepath
            old_folder = pm.get_metadata(FOLDER_KEY, "") if conn is not None else ""
        if conn is None or not project:
            return {"reconnected": 0, "missing": 0}
        certain = []
        for source in self.missing():
            for candidate, owned in self._expected_places(source["path"], project, old_folder or ""):
                # Project-owned folders are named after the file's checksum, so the place is proof enough.
                if os.path.isfile(candidate) and (owned or self.compare(source["path"], candidate) == SAME):
                    certain.append((source["path"], candidate))
                    break
        done = self.apply(certain, expected=conn) if certain else []
        left = self.missing()
        with pm.db_lock:
            if pm._conn is not conn:
                return {"reconnected": len(done), "missing": 0}
            folder = str(Path(project).parent)
            if not left and folder != old_folder:
                pm.set_metadata(FOLDER_KEY, folder)
        self._report(len(done), left)
        return {"reconnected": len(done), "missing": len(left)}

    @staticmethod
    def _report(reconnected: int, left: List[Dict[str, Any]]) -> None:
        if reconnected:
            notify(f"This project was moved. {reconnected} document{'s were' if reconnected != 1 else ' was'} "
                   "found next to it and reconnected.", "success", key="project.sources_reconnected")
        if left:
            names = ", ".join(f"“{item['name']}”" for item in left[:3]) + (" and others" if len(left) > 3 else "")
            notify(f"{len(left)} document{'s are' if len(left) != 1 else ' is'} not where this project expects: "
                   f"{names}. Your notes and highlights are kept.", "warning", title="Documents not found",
                   key=MISSING_KEY, action=NotificationAction("Locate files", LOCATE_ACTION))

    def search(self, folder: str, cancel_check: Optional[Callable[[], bool]] = None) -> List[Proposal]:
        """Look in ``folder`` and below for files named like the missing documents."""
        wanted: Dict[str, List[str]] = {}
        for source in self.missing():
            wanted.setdefault(source["name"].casefold(), []).append(source["path"])
        found: Dict[str, Proposal] = {}
        seen = 0
        for root, _folders, files in os.walk(folder):
            seen += len(files)
            if (cancel_check and cancel_check()) or seen > MAX_FILES_SEARCHED:
                break
            for name in files:
                for old_path in wanted.get(name.casefold(), ()):
                    current = found.get(old_path)
                    if current and current.match == SAME:
                        continue
                    candidate = canonical_source_path(os.path.join(root, name))
                    match = self.compare(old_path, candidate)
                    if current is None or match == SAME:
                        found[old_path] = Proposal(old_path, candidate, match)
        return list(found.values())

    def check_file(self, old_path: str, new_path: str) -> List[Proposal]:
        """A file the user chose for one document."""
        new_path = canonical_source_path(new_path)
        return [Proposal(old_path, new_path, self.compare(old_path, new_path))]

    # ------------------------------------------------------------ writing

    def _backup(self, conn: Any, project: str) -> None:
        target, partial = project + BACKUP_SUFFIX, project + BACKUP_SUFFIX + ".part"
        copy = sqlite3.connect(partial)          # a new file, never a second connection to the project
        try:
            conn.backup(copy)
        finally:
            copy.close()
        atomic_replace(partial, target)

    def apply(self, pairs: List[Tuple[str, str]], expected: Any = None) -> List[Tuple[str, str]]:
        """Point documents at their files. Returns the pairs that were changed."""
        pm, done = self.project_manager, []
        with self._write, pm.db_lock:
            conn = pm._conn
            if conn is None or (expected is not None and conn is not expected):
                return []
            used = {same_path_key(s["path"]) for s in pm.list_sources(include_removed=True)}
            self._backup(conn, pm.project_filepath)
            for old_path, new_path in pairs:
                new_path = canonical_source_path(new_path)
                if same_path_key(new_path) in used or not pm.relink_source(old_path, new_path):
                    continue
                used.add(same_path_key(new_path))
                done.append((old_path, new_path))
        if done:
            self._ui.call(lambda: self._announce(done))
        return done

    def _announce(self, pairs: List[Tuple[str, str]]) -> None:
        for old_path, new_path in pairs:
            entity = self.project_manager.get_source_entity_by_path(new_path)
            source_id = entity.id if entity else None
            self._bus.pdf_renamed.emit(DocumentEvent.PDF_RENAMED, DocumentEventPayload(
                old_path=old_path, new_path=new_path, old_source_id=source_id, new_source_id=source_id))
