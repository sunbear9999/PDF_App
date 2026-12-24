"""The To-do dock's toasts and small questions: parent offers, undo, the one-time import offer.

All notices go through ``NotificationService`` with buttons registered here once
(``install_notice_actions``); background buttons run off Qt.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QMenu

from core.models.todo_models import OPEN_STATUSES
from core.services.notifications import NotificationAction

from gui.components.todo_add import COMPLETE_PARENT, IMPORT_TO_FIND, UNDO


def _notify(ctx, message: str, level: str = "info", **options) -> None:
    service = getattr(ctx, "notification_service", None)
    if service is not None:
        service.notify(message, level, **options)


def offer_parents(ctx, widget, result: Dict[str, Any]) -> None:
    """The last open step of a parent was closed: offer the parent (never tick it silently)."""
    for parent_id in result.get("parent_offers") or []:
        row = widget._row(parent_id) or {}
        title = row.get("title") or "its parent"
        _notify(ctx, f"Every step of “{title}” is done. Mark it done too?", "success",
                key=f"todo.parent_offer.{parent_id}",
                action=NotificationAction("Mark done", COMPLETE_PARENT, {"item_ids": [parent_id]}))


def close_with_children(widget, row: Dict[str, Any]) -> None:
    """Ticking a parent with open steps asks whether the steps are done too."""
    open_steps = _open_descendants(widget, row["item_id"])
    if not open_steps:
        widget.set_status([row["item_id"]], "done")
        return
    menu = QMenu(widget)
    menu.addSection(f"“{row['title'][:40]}” has {open_steps} open step{'s' if open_steps != 1 else ''}")
    all_steps = menu.addAction(f"Mark it and its {open_steps} open steps done")
    only = menu.addAction("Mark only this one done")
    menu.addAction("Cancel")
    chosen = menu.exec(QCursor.pos())
    if chosen is all_steps:
        widget.set_status([row["item_id"]], "done", cascade=True)
    elif chosen is only:
        widget.set_status([row["item_id"]], "done")


def _open_descendants(widget, item_id: str) -> int:
    items = widget.tree.get("items") or []
    by_parent: Dict[Optional[str], list] = {}
    for item in items:
        by_parent.setdefault(item.get("parent_id"), []).append(item)
    count, stack = 0, list(by_parent.get(item_id, []))
    while stack:
        kid = stack.pop()
        count += kid["status"] in OPEN_STATUSES
        stack.extend(by_parent.get(kid["item_id"], []))
    return count


def announce_undo(ctx, result: Optional[Dict[str, Any]], message: str) -> None:
    if not result:
        return
    token = result.get("undo_token") or ""
    _notify(ctx, message, "info", key=f"todo.change.{token}", cooldown=0.5,
            action=NotificationAction("Undo", UNDO, {"token": token}) if token else None)


def announce_undone(ctx, result: Optional[Dict[str, Any]]) -> None:
    if result:
        _notify(ctx, f"Undone: {result['label']}.", "info", key="todo.undone", cooldown=0.5)


def offer_to_find_import(ctx, count: int) -> None:
    if count > 0:
        _notify(ctx, f"Your old “To find” scratchpad has {count} works. Add them to the To-do list under "
                     "Sources to find? (The scratchpad is kept.)", "info", key="todo.to_find_offer", once=True,
                duration=0, action=NotificationAction(f"Import {count}", IMPORT_TO_FIND, {}))
