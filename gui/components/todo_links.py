"""Opening what a to-do is about ("↗ Open"): one opener per link shape, plugins add theirs.

A link with ``artifact_id`` opens through ``ArtifactSourceNavigator`` (exact source
location). Add points with other link shapes register an opener for their kind with
``register_opener(kind, fn)``; ``fn(app_context, item, parent_widget) -> bool``.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

Opener = Callable[[Any, Dict[str, Any], Any], bool]
Check = Callable[[Dict[str, Any]], bool]
_OPENERS: Dict[str, Opener] = {}
_CHECKS: Dict[str, Check] = {}
_builtins_loaded = False


def register_opener(kind: str, opener: Opener, can: Optional[Check] = None) -> None:
    """``can(item)`` says whether this item can be opened (default: always)."""
    _OPENERS[kind] = opener
    _CHECKS[kind] = can or (lambda _item: True)


def unregister_opener(kind: str) -> None:
    _OPENERS.pop(kind, None)
    _CHECKS.pop(kind, None)


def _ensure_builtins() -> None:
    global _builtins_loaded
    if not _builtins_loaded:
        _builtins_loaded = True
        import gui.components.todo_widgets  # noqa: F401  (registers the built-in openers)


def can_open(item: Dict[str, Any]) -> bool:
    _ensure_builtins()
    link = item.get("link") or {}
    check = _CHECKS.get(item.get("kind") or "")
    return bool(link.get("artifact_id")) or (check is not None and check(item))


def open_item(app_context, item: Dict[str, Any], parent=None, status=None) -> bool:
    _ensure_builtins()
    opener = _OPENERS.get(item.get("kind") or "")
    if opener is not None and opener(app_context, item, parent):
        return True
    artifact_id = (item.get("link") or {}).get("artifact_id")
    if not artifact_id:
        return False
    from gui.components.artifact_source_navigator import ArtifactSourceNavigator
    navigator = ArtifactSourceNavigator(app_context, status or (lambda _text: None), parent)
    navigator.navigate(artifact_id)
    return True
