"""
core/help/progress_store.py

Persists tutorial completion status across restarts using QSettings.
Stored under: PDFMultitool / Workspace / help/tutorial_progress/<tutorial_id>
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSettings

from core.help.walkthrough_models import EXAMPLE_PROJECT, WalkthroughProgress, WalkthroughSpec

_ORG = "PDFMultitool"
_APP = "Workspace"
_PREFIX = "help/tutorial_progress/"
_WALKTHROUGH_PREFIX = "help/walkthrough/"
_LAST_KEY = "help/last_walkthrough"
# The research walkthrough's steps when progress was still saved as a position.
_OLD_ORDER = {"core.walkthrough.research": (
    "intro", "frame_question", "search_terms", "find_sources", "import_prepare", "reading_list",
    "discover_concepts", "hunt_contradictions", "read_iterate", "workspace_map", "draft_verify")}


def fitted(spec: WalkthroughSpec, progress: WalkthroughProgress) -> WalkthroughProgress:
    """Saved progress in ``spec`` as it is now: steps it no longer has are left out."""
    steps = [step.id for step in spec.steps]
    progress.done &= set(steps)
    if progress.step_id and progress.step_id not in steps:      # that step was removed: the first one not done
        progress.step_id = next((step for step in steps if step not in progress.done), steps[0] if steps else "")
    return progress


class ProgressStore:
    """
    Tracks which tutorials the user has completed.

    Uses the same QSettings org/app as the rest of Papyrus so all user
    state lives in one place.
    """

    in_project: Any = None          # ProjectProgress (core/help/project_progress.py), set by PapyrusCore

    def __init__(self) -> None:
        self._settings = QSettings(_ORG, _APP)

    def place_for(self, spec: WalkthroughSpec) -> Any:
        """Where progress in ``spec`` is kept: in the copy it is about, or on this computer."""
        return self.in_project if self.in_project is not None and spec.context == EXAMPLE_PROJECT else self

    def mark_completed(self, tutorial_id: str) -> None:
        self._settings.setValue(f"{_PREFIX}{tutorial_id}", True)
        self._settings.sync()

    def is_completed(self, tutorial_id: str) -> bool:
        return self._settings.value(f"{_PREFIX}{tutorial_id}", False, type=bool)

    def get_all_completed(self) -> list[str]:
        self._settings.beginGroup("help/tutorial_progress")
        ids = list(self._settings.childKeys())
        self._settings.endGroup()
        return ids

    def reset_tutorial(self, tutorial_id: str) -> None:
        self._settings.remove(f"{_PREFIX}{tutorial_id}")
        self._settings.sync()

    def reset_all(self) -> None:
        self._settings.beginGroup("help/tutorial_progress")
        self._settings.remove("")
        self._settings.endGroup()
        self._settings.sync()

    # ------------------------------------------------------------------
    # Guided walkthrough progress, by step id
    # ------------------------------------------------------------------

    def save_walkthrough(self, walkthrough_id: str, progress: WalkthroughProgress) -> None:
        base = f"{_WALKTHROUGH_PREFIX}{walkthrough_id}/"
        for key, value in (("step_id", progress.step_id), ("done_ids", sorted(progress.done)),
                           ("checked_ids", sorted(progress.checked)), ("completed", progress.completed),
                           ("version", progress.version)):
            self._settings.setValue(base + key, value)
        self._settings.sync()

    def load_walkthrough(self, spec: WalkthroughSpec) -> WalkthroughProgress:
        """Progress in ``spec`` as it is now: steps it no longer has are left out."""
        base = f"{_WALKTHROUGH_PREFIX}{spec.id}/"
        steps = [step.id for step in spec.steps]
        step_id = str(self._settings.value(f"{base}step_id", "") or "")
        done = set(self._list(f"{base}done_ids"))
        old_index = self._settings.value(f"{base}step_index", None)
        if not step_id and old_index is not None:           # saved as a position, before step ids were
            order = _OLD_ORDER.get(spec.id, steps)
            position = min(max(0, int(old_index)), len(order) - 1)
            step_id, done = order[position], set(order[:position])
        completed = self._settings.value(f"{base}completed", False, type=bool) or self.is_completed(spec.id)
        return fitted(spec, WalkthroughProgress(step_id, done, set(self._list(f"{base}checked_ids")), bool(completed),
                                                str(self._settings.value(f"{base}version", "") or "")))

    def _list(self, key: str) -> list[str]:
        value = self._settings.value(key, [])
        return [value] if isinstance(value, str) and value else [str(entry) for entry in value or []]

    def last_walkthrough(self) -> str:
        """The one that was on screen last, or "" when the user went back to the list."""
        return str(self._settings.value(_LAST_KEY, "") or "")

    def set_last_walkthrough(self, walkthrough_id: str) -> None:
        self._settings.setValue(_LAST_KEY, walkthrough_id)

    def reset_walkthrough(self, walkthrough_id: str) -> None:
        self._settings.remove(f"{_WALKTHROUGH_PREFIX}{walkthrough_id}")
        self.reset_tutorial(walkthrough_id)

    def reset_all_walkthroughs(self) -> None:
        self._settings.remove(_WALKTHROUGH_PREFIX.rstrip("/"))
        self.reset_all()
