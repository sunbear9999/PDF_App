"""Progress in the example project's walkthroughs, kept in the copy it is about.

Every copy is a project of its own, so each has its own place: returning to an earlier copy returns to
where the user was in it, and starting over starts at the first step. While no copy is open nothing is saved.
"""
from __future__ import annotations

import json
from typing import Any, Callable

from core.help.progress_store import fitted
from core.help.walkthrough_models import WalkthroughProgress, WalkthroughSpec

KEY = "walkthrough_progress"


class ProjectProgress:
    """The part of ``ProgressStore`` a walkthrough session uses."""

    def __init__(self, project_manager: Any, is_open: Callable[[], bool]) -> None:
        self._pm, self._is_open = project_manager, is_open

    def load_walkthrough(self, spec: WalkthroughSpec) -> WalkthroughProgress:
        saved = self._read().get(spec.id)
        saved = saved if isinstance(saved, dict) else {}
        return fitted(spec, WalkthroughProgress(
            str(saved.get("step_id") or ""), _texts(saved.get("done")), _texts(saved.get("checked")),
            bool(saved.get("completed")), str(saved.get("version") or "")))

    def save_walkthrough(self, walkthrough_id: str, progress: WalkthroughProgress) -> None:
        self._write(walkthrough_id, {
            "step_id": progress.step_id, "done": sorted(progress.done), "checked": sorted(progress.checked),
            "completed": progress.completed, "version": progress.version})

    def reset_walkthrough(self, walkthrough_id: str) -> None:
        self._write(walkthrough_id, None)

    def _read(self) -> dict[str, Any]:
        if not self._is_open():
            return {}
        try:
            data = json.loads(self._pm.get_metadata(KEY, "") or "{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, walkthrough_id: str, value: Any) -> None:
        if not self._is_open():
            return
        data = self._read()
        data.pop(walkthrough_id, None)
        if value is not None:
            data[walkthrough_id] = value
        self._pm.set_metadata(KEY, json.dumps(data))


def _texts(value: Any) -> set[str]:
    return {str(item) for item in value} if isinstance(value, list) else set()
