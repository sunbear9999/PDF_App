"""``api.todo``: the To-do list for plugins.

Plugins extend the To-do list the same way the built-ins do::

    def on_load(self, api):
        api.todo.register_group("papers_to_annotate", "Papers to annotate", icon="📝")
        api.todo.register_kind("zotero_item", "Zotero item", group="sources_to_find", icon="Z",
                               completion="suggest")
        api.todo.register_template({"name": "Lab notebook week", "items": [{"title": "Plan experiments"}]})
        api.todo.on_completed(self._ticked)            # item ids, e.g. start a job when "Index" is ticked

    # off the Qt thread (api.tasks), because it writes to the project database:
    api.todo.import_items([{"title": "Read: Smith 2019", "kind": "zotero_item",
                            "link": {"ref": "zotero:ABCD1234"}}], origin_label="Imported from Zotero")

Everything registered here is removed when the plugin unloads; items it added stay on
the user's list as text (their kind falls back to a plain task). Item ``link['ref']`` is
the duplicate key: adding the same thing twice appends a note instead of a copy.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from core.registries.todo_registry import (
    COMPLETION_NONE, TodoGroupSpec, TodoKindSpec, TodoTemplateSpec, get_todo_registry,
)


class TodoPluginApi:
    def __init__(self, core: Any, plugin_id: str) -> None:
        self._core = core
        self._plugin_id = plugin_id or "_unknown"
        self._subscriptions: List[tuple] = []

    @property
    def _service(self):
        service = getattr(self._core, "todo_service", None)
        if service is None:
            raise RuntimeError("The To-do list is not available.")
        return service

    # -------------------------------------------------------- registrations
    def register_group(self, key: str, label: str, *, icon: str = "", order: int = 800, collapsed: bool = False,
                       description: str = "") -> None:
        get_todo_registry().register_group(TodoGroupSpec(key, label, icon, order, collapsed, description,
                                                         self._plugin_id))

    def register_kind(self, kind: str, label: str, *, group: str = "", icon: str = "",
                      completion: str = COMPLETION_NONE, widget_type: str = "", container: bool = False,
                      dedupe: Optional[Callable[[Dict[str, Any]], str]] = None, description: str = "") -> None:
        """``completion``: "none", "suggest" ("looks done") or "auto" (ticked, with Undo) when you call
        ``resolve_linked``. ``dedupe(link)`` defaults to ``link['ref']``."""
        extra = {"dedupe": dedupe} if dedupe is not None else {}
        get_todo_registry().register_kind(TodoKindSpec(
            kind, label, group, icon, container=container, completion=completion, widget_type=widget_type,
            description=description, plugin_id=self._plugin_id, **extra))

    def register_template(self, template: Dict[str, Any], *, order: int = 500) -> str:
        """A starter plan (see ``core.services.todo.templates`` for the shape). Returns its id."""
        from core.services.todo.templates import validate
        cleaned = validate(dict(template, id=f"{self._plugin_id}.{template.get('id') or template.get('name')}"))
        get_todo_registry().register_template(TodoTemplateSpec(
            cleaned["id"], cleaned["name"], lambda data=cleaned: dict(data), cleaned.get("description", ""),
            order, self._plugin_id))
        return cleaned["id"]

    # --------------------------------------------------------------- writes
    def add(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """Add one item (off the Qt thread). Returns the add result (status, item_id, list_id…)."""
        request = dict(request)
        request.setdefault("origin", {"action": "plugin", "plugin_id": self._plugin_id,
                                      "label": f"Added by {self._plugin_id}"})
        return self._service.add(request)

    def import_items(self, items: List[Dict[str, Any]], *, list_id: str = "", origin_label: str = "") -> Dict[str, Any]:
        """Add many items in one undoable step (off the Qt thread)."""
        origin = {"action": "plugin", "plugin_id": self._plugin_id,
                  "label": origin_label or f"Imported by {self._plugin_id}"}
        return self._service.import_items(items, list_id=list_id, origin=origin)

    def resolve_linked(self, kind: str, ref: str, reason: str) -> Dict[str, Any]:
        """Tell the list a linked thing was dealt with; the kind's completion policy decides."""
        return self._service.resolve_linked(kind, ref, reason)

    def lists(self) -> List[Dict[str, Any]]:
        return self._service.lists()

    # --------------------------------------------------------------- events
    def on_changed(self, callback: Callable[[Any], None]) -> None:
        """``callback(payload)`` after any change (``TodoPayload``: list_ids, item_ids, reason)."""
        self._subscribe(lambda event, payload: event.name == "CHANGED" and callback(payload))

    def on_completed(self, callback: Callable[[List[str]], None]) -> None:
        """``callback(item_ids)`` when items are marked done."""
        self._subscribe(lambda event, payload: event.name == "COMPLETED" and callback(list(payload.item_ids)))

    def _subscribe(self, slot: Callable) -> None:
        signal = getattr(getattr(self._core, "bus", None), "todo_changed", None)
        if signal is not None:
            signal.connect(slot)
            self._subscriptions.append((signal, slot))

    def _cleanup(self) -> None:
        for signal, slot in self._subscriptions:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._subscriptions = []
        get_todo_registry().remove_by_plugin(self._plugin_id)


__all__ = ["TodoPluginApi"]
