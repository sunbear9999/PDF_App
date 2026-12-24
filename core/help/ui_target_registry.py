"""
core/help/ui_target_registry.py

Maps stable string target IDs to live UI widgets, using weak references or
resolver callables to avoid keeping destroyed widgets alive.

Target IDs are code-level constants (e.g. "toolbar.add_pdf_btn"), never
visible text, translated strings, or widget hierarchy positions.
"""
from __future__ import annotations

import weakref
from typing import Any, Callable, Optional, Union

from PySide6.QtWidgets import QDockWidget, QWidget


# A stored ref is either a weakref to an existing widget, or a callable
# that returns one (for lazily created dock inner widgets).
_StoredRef = Union["weakref.ref[QWidget]", Callable[[], Optional[QWidget]]]


def is_showing(widget: Optional[QWidget]) -> bool:
    """Visible to the user: shown, and not inside a docked dock that sits behind another tab
    (such a dock can still report itself visible, with stale geometry)."""
    try:
        if widget is None or not widget.isVisible():
            return False
        node = widget
        while node is not None and not isinstance(node, QDockWidget):
            node = node.parentWidget()
        return node is None or node.isFloating() or not node.visibleRegion().isEmpty()
    except RuntimeError:            # deleted underneath us
        return False


class UITargetRegistry:
    """
    Central registry mapping stable target IDs to QWidget instances.

    Widgets are stored as weakrefs; resolver callables are stored directly.
    Dead weakrefs are pruned on first access to prevent unbounded accumulation.
    """

    def __init__(self) -> None:
        self._targets: dict[str, _StoredRef] = {}
        self._topic_map: dict[str, str] = {}   # target_id → help topic_id
        self._conditions: dict[str, Callable[[], bool]] = {}
        self._guide_provider: Optional[Callable[[dict], Optional[dict]]] = None

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register_widget(
        self,
        target_id: str,
        widget: QWidget,
        topic_id: str = "",
    ) -> None:
        """Register a live widget by stable ID. Stores a weakref so the registry
        cannot prevent the widget from being garbage-collected."""
        self._targets[target_id] = weakref.ref(widget)
        if topic_id:
            self._topic_map[target_id] = topic_id

    def register_resolver(
        self,
        target_id: str,
        resolver: Callable[[], Optional[QWidget]],
        topic_id: str = "",
    ) -> None:
        """Register a callable that returns the widget on demand.
        Use this for dock inner widgets that may not exist yet at registration time."""
        self._targets[target_id] = resolver
        if topic_id:
            self._topic_map[target_id] = topic_id

    def unregister(self, target_id: str) -> None:
        self._targets.pop(target_id, None)
        self._topic_map.pop(target_id, None)

    # ------------------------------------------------------------------
    # Guided steps: conditions and the guide provider
    # ------------------------------------------------------------------

    def register_condition(self, condition_id: str, check: Callable[[], bool]) -> None:
        """A named check a guided step waits for ("the Research Assistant is open")."""
        self._conditions[condition_id] = check

    def is_met(self, condition_id: str) -> bool:
        """True when the condition holds; an unregistered id means "that target is visible"."""
        check = self._conditions.get(condition_id)
        try:
            if check is not None:
                return bool(check())
            return is_showing(self.resolve(condition_id))
        except RuntimeError:        # a deleted widget behind a resolver
            return False

    def set_guide_provider(self, provider: Optional[Callable[[dict], Optional[dict]]]) -> None:
        """``provider(action) -> {"target_id", "text", "done"}`` or None.

        Turns a tutorial's ``open_dock`` / ``select_tab`` action into a step that shows
        the user which control to use, instead of doing it for them."""
        self._guide_provider = provider

    def guide_for(self, action: dict[str, Any]) -> Optional[dict]:
        provider = self._guide_provider
        if provider is None:
            return None
        try:
            guide = provider(action)
        except Exception:
            return None
        return guide if guide and guide.get("target_id") and guide.get("done") else None

    # ------------------------------------------------------------------
    # Resolution
    # ------------------------------------------------------------------

    def resolve(self, target_id: str) -> Optional[QWidget]:
        """Return the live widget for target_id, or None if gone or unregistered."""
        ref = self._targets.get(target_id)
        if ref is None:
            return None
        if isinstance(ref, weakref.ref):
            widget = ref()
            if widget is None:
                del self._targets[target_id]  # prune dead ref
                self._topic_map.pop(target_id, None)
            return widget
        # callable resolver
        return ref()

    def get_topic_id(self, target_id: str) -> Optional[str]:
        """Return the help topic ID associated with the given target, if any."""
        return self._topic_map.get(target_id)

    def resolve_nearest_ancestor(self, widget: QWidget) -> Optional[str]:
        """
        Walk up the widget's parent chain and return the first registered target_id found.

        Used by F1 and What's This? to map a focused/clicked widget to the nearest
        registered feature region. Returns None if no registered ancestor is found.
        """
        # Build a set of currently live resolved widgets for fast lookup
        live: dict[int, str] = {}   # id(widget) → target_id
        for tid, ref in list(self._targets.items()):
            w = self.resolve(tid)
            if w is not None:
                live[id(w)] = tid

        w: Optional[QWidget] = widget
        while w is not None:
            if id(w) in live:
                return live[id(w)]
            parent = w.parent()
            w = parent if isinstance(parent, QWidget) else None
        return None

    def all_target_ids(self) -> list[str]:
        return list(self._targets.keys())
