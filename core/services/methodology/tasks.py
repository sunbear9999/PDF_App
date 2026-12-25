"""What the library window and start-up can ask for: each call queues one background job.

Qt thread only. Results are announced as notifications; ``jobs`` signals let an open window
follow progress. Importing also prepares meaning search when an embedding model is set up;
if that part fails the documents stay usable through keyword search.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from typing import Any, Callable, Dict, List, Optional, Sequence

from core.services.methodology.document_reader import DocumentProblem
from core.services.methodology.files import Cancelled
from core.services.methodology.jobs import MethodologyJobs
from core.services.methodology.library import NEEDS_OCR, READY
from core.services.notifications import NotificationAction, notify

PREPARE_ACTION, OPEN_ACTION = "methodology.prepare_meaning", "methodology.open_library"


class MethodologyTasks:
    def __init__(self, service: Any, jobs: MethodologyJobs, reserve_workers: Optional[Callable[[int], int]] = None) -> None:
        self.service, self.jobs = service, jobs
        self._reserve_workers = reserve_workers
        jobs.succeeded.connect(self._announce)
        jobs.failed.connect(lambda _kind, message: notify(message, "error", title="Methodology Library"))

    def shutdown(self) -> None:
        self.jobs.shutdown()

    # ------------------------------------------------------------- requests
    def start_up(self) -> None:
        """Add the included books once, finish interrupted work, and drop leftover files."""
        def work(progress, cancelled):
            library = self.service.library
            result = self.service.bundled.provision(progress=progress, cancelled=cancelled)
            library.index_pending(progress=progress, cancelled=cancelled)
            result["problems"] += self.service.bundled.install_index()
            library.sweep()
            return result
        if self._start_up_needed():
            self.jobs.submit("start_up", "Preparing the Methodology Library", work)

    def _start_up_needed(self) -> bool:
        library = self.service.library
        return bool(not self.service.bundled.manifest() or self.service.bundled.pending() or library.stale_sources()
                    or self.service.bundled.index.pending()
                    or any(s["status"] == "indexing" for s in library.sources()) or library.has_leftovers())

    def restore_included(self) -> None:
        def work(progress, cancelled):
            result = self.service.bundled.provision(restore=True, progress=progress, cancelled=cancelled)
            result["problems"] += self.service.bundled.install_index()
            return result
        self.jobs.submit("restore", "Adding the included methodology books", work)

    def import_files(self, paths: Sequence[str], profile_id: str = "") -> None:
        self.jobs.submit("import", f"Adding {len(paths)} methodology document{'s' * (len(paths) != 1)}",
                         lambda progress, cancelled: self._import(list(paths), profile_id, progress, cancelled))

    def replace(self, source_id: str, path: str) -> None:
        def work(progress, cancelled):
            result = self.service.library.replace_document(source_id, path, progress=progress, cancelled=cancelled)
            return {**result, "meaning": self._meaning([source_id], progress, cancelled)}
        self.jobs.submit("replace", "Attaching a methodology document", work)

    def reindex(self, source_id: str) -> None:
        def work(progress, cancelled):
            result = self.service.library.reindex(source_id, progress=progress, cancelled=cancelled)
            return {**result, "meaning": self._meaning([source_id], progress, cancelled)}
        self.jobs.submit("reindex", "Indexing a methodology document again", work)

    def prepare_meaning(self, source_ids: Optional[Sequence[str]] = None) -> None:
        self.jobs.submit("meaning", "Preparing methodology meaning search",
                         lambda progress, cancelled: self.service.vectors.build(
                             source_ids, progress=progress, cancelled=cancelled))

    def finish_import(self) -> None:
        """Index documents a pack brought in."""
        def work(progress, cancelled):
            done = self.service.library.index_pending(progress=progress, cancelled=cancelled)
            return {"indexed": len(done), "meaning": self._meaning(done, progress, cancelled) if done else ""}
        self.jobs.submit("pack", "Indexing imported methodology documents", work)

    def recognise_text(self, source_id: str) -> None:
        self.jobs.submit("ocr", "Recognising text in a methodology document",
                         lambda progress, cancelled: self._recognise(source_id, progress, cancelled))

    # ------------------------------------------------------------ worker side
    def _import(self, paths: List[str], profile_id: str, progress, cancelled) -> Dict[str, Any]:
        result: Dict[str, Any] = {"added": [], "duplicates": [], "needs_ocr": [], "problems": [], "meaning": ""}
        new_ids = []
        for number, path in enumerate(paths, 1):
            name = os.path.basename(path)
            try:
                found = self.service.library.import_document(
                    path, cancelled=cancelled, progress=lambda message, *_: progress(f"{message}: {name}", number, len(paths)))
            except (DocumentProblem, ValueError, OSError) as problem:
                result["problems"].append(f"{name}: {problem}")
                continue
            if profile_id and self.service.profiles.get(profile_id):
                self.service.profiles.add_source(profile_id, found["source_id"])
            kind = "duplicates" if found["duplicate"] else "needs_ocr" if found["status"] == NEEDS_OCR else "added"
            result[kind].append(found["title"])
            if kind == "added":
                new_ids.append(found["source_id"])
        if new_ids:
            result["meaning"] = self._meaning(new_ids, progress, cancelled)
        return result

    def _meaning(self, source_ids, progress, cancelled) -> str:
        """Prepare meaning search if possible; the documents work without it. Returns a note for the user."""
        if not self.service.vectors.identity():
            return ""
        try:
            self.service.vectors.build(source_ids, progress=progress, cancelled=cancelled)
            return ""
        except Cancelled:
            return "Meaning search is only partly prepared; keyword search works."
        except Exception as exc:
            return f"Meaning search could not be prepared ({exc}); keyword search works."

    def _recognise(self, source_id: str, progress, cancelled) -> Dict[str, Any]:
        from core.services.document.pdf_ocr import CANCELLED_MESSAGE, ERROR_PREFIX, run_pdf_ocr
        library = self.service.library
        source = library.source(source_id)
        if source is None or source["source_type"] != "pdf" or not os.path.isfile(source["path"]):
            raise ValueError("Text recognition needs a PDF that is still in the library.")
        folder = tempfile.mkdtemp(prefix="papyrus-methodology-ocr-")
        try:
            target = os.path.join(folder, os.path.basename(source["metadata"].get("original_name") or "document.pdf"))
            report: Dict[str, Any] = {}
            outcome = run_pdf_ocr(source["path"], mode="pdf", save_path=target, cancel_check=cancelled, report=report,
                                  progress_callback=lambda done, total: progress("Recognising text", done, total),
                                  reserve_workers=self._reserve_workers)
            if cancelled() or outcome == CANCELLED_MESSAGE:
                raise Cancelled()
            if str(outcome).startswith(ERROR_PREFIX):
                raise ValueError(f"Text recognition did not finish: {str(outcome)[len(ERROR_PREFIX):]}")
            result = library.replace_document(source_id, target, progress=progress, cancelled=cancelled)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        failed = report.get("failed_pages") or []
        return {**result, "failed_pages": failed, "meaning": self._meaning([source_id], progress, cancelled)}

    # ------------------------------------------------------------ announcing
    def _announce(self, kind: str, result: Any) -> None:
        message, level = _summary(kind, result)
        if message:
            action = NotificationAction("Open library", OPEN_ACTION, {}) if level == "warning" else None
            notify(message, level, title="Methodology Library", action=action)

    def suggest_meaning(self) -> None:
        """After an answer that could only use keywords although a model is set up."""
        if self.jobs.busy or not self.service.vectors.identity() or not self.service.vectors.missing():
            return
        notify("Your methodology books are searched by keywords only. Preparing meaning search once finds better "
               "passages; it runs in the background and can take several minutes.", "info",
               title="Methodology Library", key="methodology.meaning",
               action=NotificationAction("Prepare now", PREPARE_ACTION, {}))


def _summary(kind: str, result: Any):
    if kind in {"start_up", "restore"}:
        problems = (result or {}).get("problems") or []
        added = (result or {}).get("added") or []
        if problems:
            return "Some included books could not be added. " + " ".join(problems), "warning"
        return (f"{len(added)} included book(s) are ready in the Methodology Library.", "success") if added else ("", "")
    if kind == "meaning":
        return "Meaning search is ready for your methodology books.", "success"
    if kind == "pack":
        if not result["indexed"]:
            return "", ""
        return _join(f"{result['indexed']} imported methodology document(s) are ready.", result["meaning"]), "success"
    if kind == "import":
        return _import_summary(result)
    title = result.get("title", "The document")
    if result.get("status") == NEEDS_OCR and kind == "ocr":
        return f"Text recognition found no readable text in “{title}”.", "warning"
    if result.get("status") == NEEDS_OCR:
        return f"“{title}” is scanned. Run text recognition (OCR) in the library to make it searchable.", "warning"
    if result.get("status") != READY:
        return f"“{title}” could not be indexed.", "warning"
    note = "This is a different file from the one the pack described." if result.get("different_file") else ""
    if result.get("failed_pages"):
        note = f"{len(result['failed_pages'])} page(s) could not be read."
    return _join(f"“{title}” is ready.", note, result.get("meaning", "")), "warning" if note else "success"


def _import_summary(result: Dict[str, Any]):
    parts = []
    if result["added"]:
        parts.append(f"Added {_names(result['added'])}.")
    if result["duplicates"]:
        parts.append(f"Already in the library: {_names(result['duplicates'])}.")
    if result["needs_ocr"]:
        parts.append(f"Scanned, needs text recognition (OCR): {_names(result['needs_ocr'])}.")
    if result["problems"]:
        parts.append("Could not add " + "; ".join(result["problems"]))
    level = "warning" if result["problems"] or result["needs_ocr"] else "success"
    return _join(*parts, result["meaning"]), level


def _names(titles: List[str]) -> str:
    shown = ", ".join(f"“{title}”" for title in titles[:3])
    return shown + (f" and {len(titles) - 3} more" if len(titles) > 3 else "")


def _join(*parts: str) -> str:
    return " ".join(part for part in parts if part)


__all__ = ["MethodologyTasks", "PREPARE_ACTION", "OPEN_ACTION"]
