"""“Looks done” detection: compare open to-dos with what happened elsewhere in the project.

Pure functions over a ``TodoService``; they read and write through it, so every change
is undoable and announced like any other. ``TodoDetectors`` (``detectors.py``) calls them
off the Qt thread when the project changes.

* **Sources to find** look done once a matching work is in the project (DOI, or title
  with the same year, as the Reading List's "In project" badge decides).
* **Passages to read** (page ranges) look done once the reader settles on the range's
  last page.
* **Housekeeping** (Index, OCR) is ticked when the job for that source finishes: the
  outcome is unambiguous, and the toast offers Undo.
* **Claims** look done once the workspace gets a new connection to that claim.

A suggestion the user dismissed is never offered again for the same reason.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Sequence

OPEN = "status IN ('todo','ongoing','waiting') AND list_id IN (SELECT list_id FROM todo_lists WHERE archived=0)"
FOUND_REASON = "A matching work is now in your project"
PAGE_SLACK = 2                     # settling a page or two past the range still counts as having read it
COMPLETE = "complete"


def stage_ref(stage: str, source_id: str) -> str:
    """Duplicate key of a "run this stage for this source" housekeeping item."""
    return f"stage:{stage}:{source_id}"


def ocr_ref(source_id: str) -> str:
    return f"ocr:{source_id}"


def open_items(service, kind: str, where: str = "", params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    clause = f"kind=? AND {OPEN}" + (f" AND {where}" if where else "")
    return service.store.read("todo_items", clause, (kind, *params))


def _work(item: Dict[str, Any]) -> Dict[str, Any]:
    link = item.get("link") or {}
    return {"doi": link.get("doi") or "", "title": link.get("title") or "", "year": link.get("year") or "",
            "authors": link.get("authors") or []}


def _known_works(service):
    from core.services.intelligence.reading_list.known_works import KnownWorks
    pm = service.project_manager
    with pm.db_lock:
        sources = list(pm.list_sources() or [])
        return KnownWorks(service.store.conn, sources)


def in_project(known, work: Dict[str, Any]) -> bool:
    """Only the project's own works count (a plugin library such as Zotero answers "In Zotero")."""
    try:
        return known.badge(work).startswith("In project")
    except Exception:
        return False


def sweep_found_sources(service) -> List[str]:
    """Open "Sources to find" whose work is now in the project → "looks done" (never ticked)."""
    rows = [row for row in open_items(service, "source_to_find") if (row.get("link") or {}).get("title")
            or (row.get("link") or {}).get("doi")]
    if not rows:
        return []
    known = _known_works(service)
    found = [row["item_id"] for row in rows if in_project(known, _work(row))]
    return service.suggest_done(found, FOUND_REASON) if found else []


def missing_works(service, requests: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The requests whose cited work is not in the project yet (Citations → "cited works to To-do")."""
    requests = list(requests)
    if not requests:
        return []
    known = _known_works(service)
    return [r for r in requests if not in_project(known, (r.get("link") or {}))]


def range_reached(service, page: int, *, source_id: str = "", path: str = "") -> List[str]:
    """The reader settled on ``page`` (0-based PDF page): ranges read to their end → "looks done"."""
    source_id = source_id or service._source_for_path(path)
    if not source_id:
        return []
    reached = []
    for row in open_items(service, "reading_range", "source_id=?", (source_id,)):
        link = row.get("link") or {}
        start, end = link.get("start"), link.get("end")
        if (link.get("unit_kind") or "page") != "page" or not isinstance(start, int) or not isinstance(end, int):
            continue
        if end <= page <= end + PAGE_SLACK:
            reached.append(row["item_id"])
    if not reached:
        return []
    return service.suggest_done(reached, f"You read to p. {page + 1}", {"page": page})


def stage_finished(service, source_id: str, stage: str, status: str) -> Dict[str, Any]:
    """A stage finished for a source: tick its housekeeping items (Index, OCR) with Undo."""
    if status != COMPLETE or not source_id:
        return {"action": "none", "item_ids": []}
    done = service.resolve_linked("housekeeping", stage_ref(stage, source_id), f"{stage.replace('_', ' ').capitalize()} finished")
    if done.get("item_ids"):
        return done
    # A scan that needed OCR is processed again from its first stage once OCR rewrote it.
    return service.resolve_linked("housekeeping", ocr_ref(source_id), "The text layer is readable now")


def claim_connected(service, node_ids: Iterable[str]) -> List[str]:
    ids: List[str] = []
    for node_id in node_ids:
        if node_id:
            result = service.resolve_linked("claim", f"node:{node_id}", "A new connection was made to this claim")
            ids.extend(result.get("item_ids") or [])
    return ids


def has_open(service, kind: str) -> bool:
    """Cheap check so detectors skip work when no item of the kind is open."""
    with service.project_manager.db_lock:
        row = service.store.conn.execute(f"SELECT 1 FROM todo_items WHERE kind=? AND {OPEN} LIMIT 1", (kind,)).fetchone()
    return row is not None


__all__ = ["claim_connected", "has_open", "in_project", "missing_works", "ocr_ref", "open_items", "range_reached",
           "stage_finished", "stage_ref", "sweep_found_sources"]
