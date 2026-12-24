"""
core/help/progress_store.py

Persists tutorial completion status across restarts using QSettings.
Stored under: PDFMultitool / Workspace / help/tutorial_progress/<tutorial_id>
"""
from __future__ import annotations

from PySide6.QtCore import QSettings

_ORG = "PDFMultitool"
_APP = "Workspace"
_PREFIX = "help/tutorial_progress/"
_WALKTHROUGH_PREFIX = "help/walkthrough/"


class ProgressStore:
    """
    Tracks which tutorials the user has completed.

    Uses the same QSettings org/app as the rest of Papyrus so all user
    state lives in one place.
    """

    def __init__(self) -> None:
        self._settings = QSettings(_ORG, _APP)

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
    # Guided walkthrough progress (step index + checklist ticks)
    # ------------------------------------------------------------------

    def save_walkthrough_state(
        self,
        walkthrough_id: str,
        step_index: int,
        checked_ids: list[str],
        completed: bool = False,
        banner_dismissed: bool = False,
    ) -> None:
        base = f"{_WALKTHROUGH_PREFIX}{walkthrough_id}/"
        self._settings.setValue(f"{base}step_index", max(0, int(step_index)))
        self._settings.setValue(f"{base}checked_ids", sorted(set(checked_ids)))
        self._settings.setValue(f"{base}completed", bool(completed))
        self._settings.setValue(f"{base}banner_dismissed", bool(banner_dismissed))
        self._settings.sync()

    def load_walkthrough_state(self, walkthrough_id: str) -> dict:
        base = f"{_WALKTHROUGH_PREFIX}{walkthrough_id}/"
        checked = self._settings.value(f"{base}checked_ids", [])
        if isinstance(checked, str):
            checked_list = [checked] if checked else []
        else:
            checked_list = [str(c) for c in (checked or [])]
        return {
            "step_index": int(self._settings.value(f"{base}step_index", 0, type=int)),
            "checked_ids": checked_list,
            "completed": bool(self._settings.value(f"{base}completed", False, type=bool)),
            "banner_dismissed": bool(
                self._settings.value(f"{base}banner_dismissed", False, type=bool)
            ),
        }

    def reset_walkthrough_state(self, walkthrough_id: str) -> None:
        self._settings.beginGroup(f"{_WALKTHROUGH_PREFIX}{walkthrough_id}")
        self._settings.remove("")
        self._settings.endGroup()
        self._settings.sync()
