"""Compact icon buttons for Intelligence commands: one icon, the full name on hover.

Buttons registered with ``bind_artifact_action(..., widget=...)`` get their icon here by
command id, so plugins that register commands follow the same look (unknown ids keep their
text). The accessible name stays the full label for screen readers and keyboard users.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QToolBar, QToolButton
from gui.icons import with_icon

ICONS = {
    # inspector
    "intelligence.save": "save", "intelligence.verify": "check", "intelligence.reject_artifact": "close",
    "intelligence.undo": "undo", "intelligence.reset": "delete", "intelligence.show_guide": "book",
    "intelligence.show_provenance": "location", "intelligence.show_raw": "raw", "intelligence.help_focused": "help",
    "intelligence.jump_to_source": "external", "intelligence.expand_inspector": "expand", "intelligence.browse_occurrences": "menu",
    "intelligence.entity_review": "merge",
    # entities
    "intelligence.entity_merge": "merge", "intelligence.entity_never_merge": "not_equal", "intelligence.entity_subgroup": "subgroup",
    "intelligence.entity_split": "cut", "intelligence.entity_research_focus": "focus",
    "intelligence.entity_aliases": "aliases", "intelligence.entity_todo": "todo", "intelligence.send_to_workspace": "send",
    "intelligence.send_with_evidence": "quote", "intelligence.decision.todo": "todo",
    "intelligence.open_doi": "link",
    # dock
    "intelligence.review_issues": "flag", "intelligence.review_connections": "link", "intelligence.processing": "settings",
    "intelligence.browsing_guide": "help", "intelligence.reset_view_layout": "reset",
    "intelligence.event.create": "calendar", "intelligence.event.edit": "edit",
    # review queue
    "intelligence.review_save_next": "skip", "intelligence.review_skip": "redo", "intelligence.review_defer": "pause",
    "intelligence.review_undo": "undo", "intelligence.review_jump": "external", "intelligence.review_reset_queue": "reset",
    # decisions
    "intelligence.decision.confirm": "check", "intelligence.decision.reject": "close", "intelligence.decision.undo": "undo",
    "intelligence.decision.reload": "refresh", "intelligence.decision.discard": "delete", "intelligence.decision.jump_source": "jump_source",
    "intelligence.decision.jump_target": "jump_target", "intelligence.decision.jump_evidence": "quote",
    # connections
    "intelligence.connection.save": "check", "intelligence.connection.reject": "close", "intelligence.connection.skip": "redo",
    "intelligence.connection.undo": "undo", "intelligence.connection.jump": "external",
    # timeline and network filters
    "intelligence.timeline.find_entity": "search", "intelligence.timeline.add_entity": "add", "intelligence.timeline.apply": "check",
    "intelligence.network.apply": "check", "intelligence.network.all_entities": "all_items", "intelligence.network.expand_source": "jump_source",
    "intelligence.network.expand_target": "jump_target", "intelligence.network.review": "link",
}
SUFFIXES = {".previous_page": "previous", ".next_page": "next", ".help": "help", ".guide": "help"}
BUTTON_WIDTH = 34


def symbol_for(identity: str) -> str:
    if identity in ICONS:
        return ICONS[identity]
    return next((symbol for suffix, symbol in SUFFIXES.items() if identity.endswith(suffix)), "")


def iconize(widget, symbol: str, name: str, tooltip: str = "") -> None:
    """Show the icon named ``symbol``; the full ``name`` stays the accessible name and leads the tooltip."""
    if not symbol or widget is None:
        return
    tip = tooltip or widget.toolTip() or name
    tip = tip if tip.startswith(name) else f"{name} — {tip}" if tip != name else name
    if isinstance(widget, QAbstractButton):
        with_icon(widget, symbol, "")
        widget.setAccessibleName(widget.accessibleName() or name)
        widget.setObjectName("iconButton")
        widget.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        widget.setMinimumWidth(BUTTON_WIDTH)
    else:                                   # QAction: menus show icon and name, toolbars the icon only
        with_icon(widget, symbol, name)
        for owner in widget.associatedObjects():
            button = owner.widgetForAction(widget) if isinstance(owner, QToolBar) else None
            if isinstance(button, QToolButton):
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
                button.setAccessibleName(name)
    widget.setToolTip(tip)
