"""Blueprint step: add to the project's To-do list.

Adds one item (``title`` with optional ``note`` and ``steps``) or many (``items``: a JSON
list of to-do requests, e.g. the output of an earlier step). Items land in ``group_key``
(default: the top of the active list) and say which blueprint added them. Adding the same
linked thing again (same ``link.ref``) appends a note instead of a copy. The output is the
import result as JSON (added, skipped, item ids).
"""
from __future__ import annotations

import json
from typing import Any, Dict, List

from core.engine.steps.base_step import BaseStep
from core.plugins.plugin_step_protocol import StepContext

MAX_ITEMS = 200


def _lines(value: Any) -> List[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = value.splitlines()
    if isinstance(value, list):
        return [str(v).strip().lstrip("-*☐ ").strip() for v in value if str(v).strip()]
    return []


def _items(value: Any) -> List[Dict[str, Any]]:
    if isinstance(value, str) and value.strip():
        try:
            value = json.loads(value)
        except ValueError:
            return [{"title": line} for line in _lines(value)]
    if isinstance(value, dict):
        value = value.get("items") or [value]
    return [dict(v) if isinstance(v, dict) else {"title": str(v)} for v in (value or []) if v][:MAX_ITEMS]


class AddTodoStep(BaseStep):
    step_type = "ADD_TODO"
    label = "Add to To-do"
    category = "Project"
    description = ("Add an item (with sub-steps) or a list of items to the project's To-do list. "
                   "Adding the same linked thing again only appends a note.")
    input_schema = {
        "title": {"type": "string", "label": "Title (one item)"},
        "note": {"type": "string", "label": "Note"},
        "steps": {"type": "array", "label": "Sub-steps (one per line)"},
        "items": {"type": "json", "label": "Items (JSON list of to-dos; instead of title)"},
        "group_key": {"type": "string", "label": "Group key (e.g. claims_to_verify; empty = top of list)"},
    }
    output_schema = {"result": {"type": "json", "label": "Added items"}}

    def execute(self, context: StepContext, inputs: dict):
        from core.events.event_bus import EventBus
        from core.services.todo import TodoService
        requests = _items(inputs.get("items"))
        if not requests and str(inputs.get("title") or "").strip():
            requests = [{"title": str(inputs["title"]), "note": str(inputs.get("note") or ""),
                         "steps": _lines(inputs.get("steps"))}]
        if not requests:
            return self.build_result({"status": "failed", "error": "Give a title or a list of items to add."})
        group = str(inputs.get("group_key") or "").strip()
        for request in requests:
            request.setdefault("group_key", group)
        service = TodoService(context.project_manager, EventBus.get_instance())
        blueprint = getattr(context, "blueprint_id", "") or "a blueprint"
        result = service.import_items(requests, origin={"action": "blueprint", "blueprint_id": blueprint,
                                                       "label": f"Added by the blueprint “{blueprint}”"})
        summary = {"added": result["added"], "skipped": result["skipped"],
                   "item_ids": [r["item_id"] for r in result["results"]]}
        return self.build_result(json.dumps(summary))
