"""Housekeeping to-dos: setup the user chose to do later (Index for meaning search, OCR).

Notices that can wait offer **Later (To-do)** next to their main button. The item keeps
the notice's command (its ▶ button runs it) and is ticked automatically when the job
for that source finishes (``detection.stage_finished``), with Undo.

Backend-safe: no Qt. The action runs on the notification thread.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from core.services.todo.detection import ocr_ref, stage_ref

INDEX_LATER = "todo.index_later"
EMBEDDINGS_STAGE = "embeddings"
REINDEX_COMMAND = "notify:intelligence.reindex_sources"
OCR_COMMAND = "notify:ocr.show_prompt"
ORIGIN = {"action": "notice", "label": "Added from a notice (“Later”)"}


def index_request(source_id: str, title: str) -> Dict[str, Any]:
    return {"title": f"Index “{title}” for meaning search", "kind": "housekeeping",
            "note": "Meaning search (chat, Reading List General terms) only finds this source's passages by their "
                    "exact words until it is indexed.",
            "link": {"ref": stage_ref(EMBEDDINGS_STAGE, source_id), "source_id": source_id,
                     "args": {"source_ids": [source_id]}},
            "command": REINDEX_COMMAND, "widget": {"type": "plan_step", "guide": {}}, "origin": dict(ORIGIN)}


def ocr_request(source_id: str, path: str = "", stage: str = "", name: str = "") -> Dict[str, Any]:
    label = name or (path.replace("\\", "/").rsplit("/", 1)[-1] if path else "this source")
    ref = stage_ref(stage, source_id) if stage else ocr_ref(source_id)
    return {"title": f"Run OCR on “{label}”", "kind": "housekeeping",
            "note": "Intelligence is paused for this source until it has a readable text layer.",
            "link": {"ref": ref, "source_id": source_id, "path": path,
                     "args": {"source_id": source_id, "path": path, "stage": stage}},
            "command": OCR_COMMAND, "widget": {"type": "plan_step", "guide": {}}, "origin": dict(ORIGIN)}


def index_requests(source_ids: Iterable[str], titles: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    titles = titles or {}
    return [index_request(sid, titles.get(sid) or sid) for sid in source_ids if sid]


def later_action(source_ids: List[str], titles: Dict[str, str]):
    """The notice button that puts "Index …" items on the To-do list."""
    from core.services.notifications import NotificationAction
    return NotificationAction("Later (To-do)", INDEX_LATER, {"source_ids": list(source_ids), "titles": dict(titles)})


def install(notifications, todo_service) -> None:
    """Register the "Later (To-do)" action once (PapyrusCore composition)."""
    if notifications is None or todo_service is None:
        return

    def run(payload: Dict[str, Any]) -> None:
        requests = index_requests(payload.get("source_ids") or [], payload.get("titles") or {})
        result = todo_service.import_items(requests, origin=dict(ORIGIN))
        added, token = int(result.get("added") or 0), result.get("undo_token") or ""
        from core.services.notifications import NotificationAction
        undo = NotificationAction("Undo", "todo.undo", {"token": token}) if added and token else None
        notifications.notify(
            f"Added {added} to your To-do list under Housekeeping; each is ticked once it is indexed."
            if added else "Already on your To-do list under Housekeeping.",
            "success" if added else "info", key="todo.index_later", cooldown=0.5, action=undo)

    notifications.register_action(INDEX_LATER, run)


__all__ = ["INDEX_LATER", "index_request", "index_requests", "install", "later_action", "ocr_request"]
