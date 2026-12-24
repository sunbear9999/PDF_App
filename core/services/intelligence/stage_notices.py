"""Toast when a processing stage fails, with a Retry button.

Subscribes to the scheduler's stage listener (every recorded outcome). Only
``failed`` outcomes are announced: cancellations are the user's own doing and
blocked stages already explain themselves in the Processing view (and the OCR
prompt for scanned pages). The message is built on a background thread, because
the listener runs where the stage is finalized (often the Qt thread) and reading
the error and source title touches the database.
"""
from __future__ import annotations

import threading
from typing import Any, Dict

from core.services.notifications import NotificationAction

RETRY_ACTION = "intelligence.retry_stage"
FAILED = "failed"
# One toast per stage per minute: a batch failing for one reason (model server
# down) shows once; the Processing view lists every affected source.
COOLDOWN_S = 60.0
MAX_ERROR_CHARS = 160


class StageFailureNotices:
    def __init__(self, project_manager, scheduler, stage_registry=None, notifications=None):
        self.project_manager = project_manager
        self.scheduler = scheduler
        self.stage_registry = stage_registry
        self.notifications = notifications
        if notifications is not None:
            notifications.register_action(RETRY_ACTION, self._retry)
        if scheduler is not None and hasattr(scheduler, "add_stage_listener"):
            scheduler.add_stage_listener(self._on_stage)

    def _on_stage(self, source_id, stage, status) -> None:
        if status != FAILED or self.notifications is None:
            return
        threading.Thread(target=self.announce, args=(source_id, stage),
                         name="stage-failure-notice", daemon=True).start()

    def announce(self, source_id: str, stage: str) -> bool:
        error, title = self._details(source_id, stage)
        label = self._label(stage)
        reason = f": {error[:MAX_ERROR_CHARS]}{'…' if len(error) > MAX_ERROR_CHARS else ''}" if error else "."
        message = f"{label} failed for “{title}”{reason} The Processing view lists any other source it failed for."
        return self.notifications.notify(
            message, "warning", title="Processing step failed",
            key=f"stage_failed.{stage}", cooldown=COOLDOWN_S,
            action=NotificationAction("Retry", RETRY_ACTION, {"source_id": source_id, "stage": stage}))

    def _details(self, source_id: str, stage: str):
        pm = self.project_manager
        db = getattr(pm, "db_intelligence", None)
        error, title = "", source_id
        try:
            lock = getattr(pm, "db_lock", None) or threading.Lock()
            with lock:
                status: Dict[str, Any] = (db.get_stage_statuses(source_id) or {}).get(stage) or {} if db else {}
            error = str(status.get("error_text") or "").strip()
            source = next((s for s in pm.list_sources() or [] if s.get("id") == source_id), {}) or {}
            path = str(source.get("path") or "").replace("\\", "/")
            title = source.get("title") or path.rsplit("/", 1)[-1] or source_id
        except Exception:
            pass
        return error, title

    def _label(self, stage: str) -> str:
        spec = self.stage_registry.get(stage) if self.stage_registry is not None else None
        return getattr(spec, "label", "") or stage.replace("_", " ").capitalize()

    def _retry(self, payload) -> None:
        source_id, stage = payload.get("source_id"), payload.get("stage")
        if not source_id or not stage or self.scheduler is None:
            return
        from core.services.intelligence.index_coverage import was_queued
        jobs = self.scheduler.enqueue_source(source_id, stages=[stage], force_stages=[stage])
        queued = was_queued(self.scheduler, jobs, source_id, stage)
        self.notifications.notify(f"{self._label(stage)} queued again." if queued
                                  else "Nothing was queued: the source is gone or already processing.",
                                  "info")
