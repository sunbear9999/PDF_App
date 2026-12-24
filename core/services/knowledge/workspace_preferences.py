"""User-level workspace preferences (Settings → Workspace), stored with the app's other settings.

Pass ``settings`` (any object with ``value``/``setValue``) to keep tests away from the real
config; by default this uses ``QSettings("PDFMultitool", "Workspace")``.
"""
from __future__ import annotations

from typing import Any, Dict

PREFIX = "workspace_prefs/"
# key -> (default, minimum, maximum) ; bools have no range
DEFAULTS: Dict[str, Any] = {
    "open_connection_details": True,   # a new connection opens its details window (strength, notes…)
    "show_more_tools": False,          # start with the second toolbar row open
    "ghost_threshold": 75,             # default similarity (%) for ghost links
    "find_evidence_results": 12,       # passages listed by Find Evidence
}
RANGES = {"ghost_threshold": (60, 95), "find_evidence_results": (5, 30)}


class WorkspacePreferences:
    def __init__(self, settings=None):
        self._settings = settings

    @property
    def settings(self):
        if self._settings is None:
            from PySide6.QtCore import QSettings
            self._settings = QSettings("PDFMultitool", "Workspace")
        return self._settings

    def get(self, key: str):
        default = DEFAULTS[key]
        raw = self.settings.value(PREFIX + key, default)
        if isinstance(default, bool):
            return raw if isinstance(raw, bool) else str(raw).strip().lower() in {"1", "true", "yes", "on"}
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return default
        low, high = RANGES.get(key, (value, value))
        return max(low, min(high, value))

    def set(self, key: str, value) -> None:
        if key not in DEFAULTS:
            raise KeyError(key)
        self.settings.setValue(PREFIX + key, value)

    def reset(self) -> None:
        for key, default in DEFAULTS.items():
            self.set(key, default)


def preferences(ctx=None):
    """The app context's preferences, or None for a context without them (tests, headless use):
    callers then keep the non-interactive behaviour (no popups)."""
    existing = getattr(ctx, "workspace_preferences", None) if ctx is not None else None
    return existing if isinstance(existing, WorkspacePreferences) else None
