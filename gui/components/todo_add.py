"""The one "Add to To-do" gesture, shared by every add point (Reading List, entities, reviews…).

* ``add_to_todo(ctx, request)`` adds silently with the add point's defaults and raises a
  toast: "Added under Entities to investigate · Show · Undo".
* ``add_to_todo(ctx, request, interactive=True)`` (Shift+click, "Add to To-do…") opens the
  quick-add dialog first, prefilled with the request.
* Duplicates say where the existing item is; a whole Reading List added again offers
  "Add n new" instead of duplicating its tree.

``request`` is a ``TodoAddRequest`` dict: ``title``, ``kind``, ``link`` (with a stable
``ref`` and, when there is one, ``source_id``), optional ``note``, ``children``,
``widget``, ``origin``. Toast buttons are NotificationService actions registered once by
``install_todo_actions``: **Show** (Qt) opens the To-do dock on the item's own list and
highlights it, **Undo** and **Add new** run off Qt.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from core.models import todo_models as m
from core.services.notifications import NotificationAction
from gui.components.todo_commands import shared_commands

SHOW, UNDO, ADD_NEW = "todo.show", "todo.undo", "todo.add_new_children"
COMPLETE_PARENT, IMPORT_TO_FIND = "todo.complete_parent", "todo.import_to_find"
DOCK_ID = "todo"
ADD_LABEL = "☐ Add to To-do"
ADD_MORE_LABEL = "☐ Add to To-do…"


def add_to_todo(app_context, request: Dict[str, Any], *, interactive: bool = False, parent=None) -> bool:
    """Add ``request`` (or open the quick-add dialog when ``interactive``). False without a project."""
    if getattr(app_context, "todo_service", None) is None:
        return False
    if interactive:
        from gui.components.todo_quick_add import open_quick_add
        return open_quick_add(app_context, request, parent) is not None
    request = dict(request)
    request.setdefault("origin", {})
    return shared_commands(app_context).write(
        "add", lambda result: announce(app_context, result, request), request=request)


def announce(app_context, result: Optional[Dict[str, Any]], request: Optional[Dict[str, Any]] = None) -> None:
    """The toast for an add result. Safe from any thread (only calls ``notify``)."""
    service = getattr(app_context, "notification_service", None)
    if service is None or not result:
        return
    message, actions = _message(result, request)
    show = NotificationAction("Show", SHOW, {"list_id": result["list_id"], "item_id": result["item_id"]})
    buttons = [show] + actions
    service.notify(message, "success" if result["status"] != m.DUPLICATE else "info",
                   key=f"todo.add.{result['status']}.{result['item_id']}", cooldown=0.5,
                   action=buttons[0], extra_actions=tuple(buttons[1:]))


def _where(result: Dict[str, Any]) -> str:
    group, title = result.get("group_title") or "", result.get("list_title") or ""
    if group:
        elsewhere = result.get("active_list_id") and result.get("list_id") != result.get("active_list_id")
        return f"under {group}" + (f" in “{title}”" if title and elsewhere else "")
    return f"in “{title}”" if title else "on your list"


def _message(result: Dict[str, Any], request: Optional[Dict[str, Any]]):
    status, where = result["status"], _where(result)
    undo = [NotificationAction("Undo", UNDO, {"token": result.get("undo_token", "")})] \
        if result.get("undo_token") else []
    if status == m.ADDED:
        return f"Added {where}.", undo
    if status == m.NOTE_APPENDED:
        return f"Already on your list {where}; your note was added to it.", undo
    if status == m.CHILDREN_ADDED:
        return f"Added {len(result.get('added_ids') or ())} new items {where}.", undo
    if status == m.HAS_NEW and request:
        count = int(result.get("new_children") or 0)
        again = dict(request, append_new_children=True)
        label = f"Add {count} new"
        return (f"Already on your list {where}; {count} new item{'s' if count != 1 else ''} since.",
                [NotificationAction(label, ADD_NEW, {"request": again})])
    done = " (done)" if result.get("item_status") in m.CLOSED_STATUSES else ""
    return f"Already on your list {where}{done}.", []


# ------------------------------------------------------------------ actions
def install_todo_actions(app_context) -> None:
    """Register the toast buttons (once, on the Qt thread, when toasts are installed)."""
    service = getattr(app_context, "notification_service", None)
    if service is None:
        return
    service.register_action(SHOW, lambda payload: show_item(app_context, **payload), on_ui=True)
    service.register_action(UNDO, lambda payload: _undo(app_context, payload.get("token", "")))
    service.register_action(ADD_NEW, lambda payload: _add_new(app_context, payload.get("request") or {}))
    service.register_action(COMPLETE_PARENT,
                            lambda payload: app_context.todo_service.set_status(payload.get("item_ids") or [], "done"))
    service.register_action(IMPORT_TO_FIND, lambda _payload: _import_to_find(app_context))


def show_item(app_context, list_id: str = "", item_id: str = "") -> bool:
    """Open the To-do dock, switch to ``list_id`` and highlight ``item_id``."""
    manager = getattr(app_context, "dock_manager", None)
    if manager is None:
        return False
    dock = manager.spawn(DOCK_ID)
    widget = dock.widget() if dock is not None else None
    reveal = getattr(widget, "reveal", None)
    if reveal is None:
        return False
    reveal(list_id, item_id)
    return True


def _undo(app_context, token: str) -> None:            # runs off Qt (NotificationService thread)
    result = app_context.todo_service.undo(token)
    app_context.notification_service.notify(f"Undone: {result['label']}.", "info", key="todo.undone", cooldown=0.5)


def _add_new(app_context, request: Dict[str, Any]) -> None:   # runs off Qt
    result = app_context.todo_service.add(request)
    announce(app_context, result, request)


def _import_to_find(app_context) -> None:                     # runs off Qt
    result = app_context.todo_service.import_scratchpad(accept=True)
    token = result.get("undo_token", "")
    app_context.notification_service.notify(
        f"Imported {result['added']} sources to find from the To find scratchpad "
        f"({result['skipped']} were already on your list).", "success", key="todo.to_find_imported",
        action=NotificationAction("Undo", UNDO, {"token": token}) if token else None)


# ---------------------------------------------------------- selection add
# Widgets that can turn their current selection into a request register a provider here;
# the global "Add Selection to To-do" shortcut asks the focused widget, then its parents.
_providers = None                                   # weakref.WeakKeyDictionary, made on first use


def register_selection_provider(widget, provider) -> None:
    """``provider(interactive)`` returns a request dict (or None when nothing is selected)."""
    global _providers
    import weakref
    if _providers is None:
        _providers = weakref.WeakKeyDictionary()
    _providers[widget] = provider


def selection_request(widget) -> Optional[Dict[str, Any]]:
    """The request from the nearest provider at or above ``widget`` (None when none answers)."""
    while widget is not None and _providers:
        provider = _providers.get(widget)
        if provider is not None:
            request = provider()
            if request:
                return request
        widget = widget.parentWidget() if hasattr(widget, "parentWidget") else None
    return None


def add_selection(app_context, *, interactive: bool = False) -> bool:
    """The ``todo.add_selection`` shortcut: add whatever the focused panel has selected."""
    from PySide6.QtWidgets import QApplication
    request = selection_request(QApplication.focusWidget())
    if request is None:
        service = getattr(app_context, "notification_service", None)
        if service is not None:
            service.notify("Nothing to add here: select an entity, a passage, a card or a review first.", "info",
                           key="todo.add_selection.none", cooldown=2)
        return False
    return add_to_todo(app_context, request, interactive=interactive)


def resolve_linked(app_context, kind: str, ref: str, reason: str) -> None:
    """Tell the To-do list a linked thing was dealt with (ticks or "looks done", per kind). Off Qt."""
    if getattr(app_context, "todo_service", None) is None or not ref:
        return
    shared_commands(app_context).write("resolve_linked", lambda _result: None, kind=kind, ref=ref, reason=reason)
