"""To-do templates: starter plans with blanks, saved in the app (not the project).

A template is a plain dict, so it travels in ``.ppack`` files and through ``api.todo``::

    {"id": "user.ab12…", "name": "Literature review", "description": "…", "version": 1,
     "blanks": [{"key": "question", "label": "Research question", "placeholder": "…"}],
     "root": "Research plan: {question}",          # optional: everything goes under one item
     "items": [{"title": "Find sources on {question}", "note": "…", "group_key": "", "tags": [],
                "command": "dock:intelligence", "guide": {"walkthrough_step": "find_sources"},
                "children": [ … ]}]}

``{key}`` in a title or note is replaced by the blank's answer. ``command`` is what the
item's ▶ button runs (``dock:<id>``, ``notify:<action>``, or a command a plugin
registered); ``guide`` is what its "Show me" highlights, using the existing guidance.

**Portability.** Saving part of a list as a template keeps structure, titles, notes,
groups, tags, commands and guides. Links to project things (a source, an entity) and
live cards are dropped: the item keeps its text. ``from_items`` reports what was dropped
so the dialog can show it before saving.

Pure functions plus ``TemplateStore`` (JSON files in a folder). No Qt, no database.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

TEMPLATE_VERSION = 1
MAX_NODES = 300
MAX_DEPTH = 6
MAX_BLANKS = 10
MAX_TEXT = 300
MAX_NOTE = 4000
_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,29}$")
_BLANK = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]{0,29})\}")
EMPTY_BLANK = "…"


# ------------------------------------------------------------------ validation
def _text(value: Any, limit: int = MAX_TEXT) -> str:
    return " ".join(str(value or "").split())[:limit]


def _guide(value: Any) -> Dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    out = {k: _text(value.get(k), 120) for k in ("walkthrough_step", "target_id", "text") if value.get(k)}
    hooks = [_text(h, 60) for h in value.get("hooks") or [] if _text(h, 60)]
    if hooks:
        out["hooks"] = hooks[:8]
    return out


def _node(raw: Any, depth: int, counter: List[int]) -> Dict[str, Any]:
    if not isinstance(raw, dict) or not _text(raw.get("title")):
        raise ValueError("Every template item needs a title.")
    if depth > MAX_DEPTH:
        raise ValueError(f"Templates can nest at most {MAX_DEPTH} levels.")
    counter[0] += 1
    if counter[0] > MAX_NODES:
        raise ValueError(f"A template can hold at most {MAX_NODES} items.")
    node = {"title": _text(raw.get("title")), "note": str(raw.get("note") or "")[:MAX_NOTE]}
    for key in ("group_key", "command"):
        if raw.get(key):
            node[key] = _text(raw[key], 120)
    tags = [_text(t, 60) for t in raw.get("tags") or [] if _text(t, 60)]
    if tags:
        node["tags"] = tags[:20]
    if _guide(raw.get("guide")):
        node["guide"] = _guide(raw.get("guide"))
    node["children"] = [_node(child, depth + 1, counter) for child in raw.get("children") or []]
    return node


def validate(data: Any) -> Dict[str, Any]:
    """A cleaned copy of ``data``, or ValueError saying what is wrong (imports, plugins, the editor)."""
    if not isinstance(data, dict):
        raise ValueError("A to-do template must be a JSON object.")
    name = _text(data.get("name"), 120)
    if not name:
        raise ValueError("A to-do template needs a name.")
    blanks = []
    for raw in (data.get("blanks") or [])[:MAX_BLANKS]:
        key = str((raw or {}).get("key") or "")
        if not _KEY.match(key):
            raise ValueError(f"Blank keys are letters, digits and _ (got {key!r}).")
        blanks.append({"key": key, "label": _text(raw.get("label") or key, 120),
                       "placeholder": _text(raw.get("placeholder"), 200), "default": _text(raw.get("default"), 200)})
    items = data.get("items") or []
    if not isinstance(items, list) or not items:
        raise ValueError("A to-do template needs at least one item.")
    counter = [0]
    template = {"id": _text(data.get("id"), 80) or new_id(), "name": name,
                "description": str(data.get("description") or "")[:MAX_NOTE], "version": TEMPLATE_VERSION,
                "blanks": blanks, "items": [_node(item, 1, counter) for item in items]}
    if _text(data.get("root")):
        template["root"] = _text(data.get("root"))
    return template


def new_id() -> str:
    return "user." + uuid.uuid4().hex[:12]


def count_nodes(nodes: Iterable[Dict[str, Any]]) -> int:
    return sum(1 + count_nodes(node.get("children") or []) for node in nodes)


# ------------------------------------------------------------------ applying
def fill(text: str, values: Dict[str, Any], blanks: Iterable[str]) -> str:
    """Replace ``{key}`` for declared blanks only; an unanswered blank shows "…"."""
    declared = set(blanks)

    def answer(match):
        key = match.group(1)
        if key not in declared:
            return match.group(0)
        value = " ".join(str(values.get(key) or "").split())
        return value or EMPTY_BLANK
    return _BLANK.sub(answer, str(text or ""))


def _request(node: Dict[str, Any], values: Dict[str, Any], keys: List[str], top: bool) -> Dict[str, Any]:
    request = {"title": fill(node["title"], values, keys)[:MAX_TEXT], "kind": "task",
               "note": fill(node.get("note") or "", values, keys), "tags": list(node.get("tags") or []),
               "command": node.get("command") or "",
               "children": [_request(child, values, keys, False) for child in node.get("children") or []]}
    if node.get("guide") or node.get("command"):
        request["widget"] = {"type": "plan_step", "guide": dict(node.get("guide") or {})}
    if top and node.get("group_key"):
        request["group_key"] = node["group_key"]
    return request


def to_requests(template: Dict[str, Any], values: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """The ``TodoAddRequest`` dicts that add this template (one root item when it has ``root``)."""
    values = dict(values or {})
    keys = [b["key"] for b in template.get("blanks") or []]
    requests = [_request(node, values, keys, True) for node in template.get("items") or []]
    if template.get("root"):
        for child in requests:
            child.pop("group_key", None)
        root = {"title": fill(template["root"], values, keys)[:MAX_TEXT], "kind": "task",
                "note": fill(template.get("description") or "", values, keys), "children": requests}
        return [root]
    return requests


# ------------------------------------------------------------- saving a list
def from_items(items: List[Dict[str, Any]], root_ids: List[str], groups: Optional[Dict[str, str]] = None
               ) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """Template nodes for ``root_ids`` (with their sub-steps) and a report of what was dropped.

    ``groups`` maps group ids to built-in group keys so a top item keeps its group.
    """
    by_parent: Dict[Optional[str], List[Dict[str, Any]]] = {}
    by_id = {item["item_id"]: item for item in items}
    for item in items:
        by_parent.setdefault(item.get("parent_id"), []).append(item)
    for siblings in by_parent.values():
        siblings.sort(key=lambda row: row.get("position") or 0)
    dropped: List[Dict[str, str]] = []
    wanted = [i for i in root_ids if i in by_id]
    roots = [i for i in wanted if not _has_ancestor(by_id, i, set(wanted))]
    nodes = [_portable(by_id[i], by_parent, groups or {}, dropped, True) for i in roots]
    return nodes, dropped


def _has_ancestor(by_id, item_id: str, wanted: set) -> bool:
    parent = (by_id.get(item_id) or {}).get("parent_id")
    while parent:
        if parent in wanted:
            return True
        parent = (by_id.get(parent) or {}).get("parent_id")
    return False


def _portable(item: Dict[str, Any], by_parent, groups, dropped, top: bool) -> Dict[str, Any]:
    node: Dict[str, Any] = {"title": item.get("title") or "Untitled", "note": item.get("note") or ""}
    if item.get("tags"):
        node["tags"] = list(item["tags"])
    if item.get("command"):
        node["command"] = item["command"]
    widget = item.get("widget") or {}
    if widget.get("type") == "plan_step" and widget.get("guide"):
        node["guide"] = dict(widget["guide"])
    elif widget:
        dropped.append({"title": node["title"], "what": "its live card (the text is kept)"})
    if (item.get("link") or {}) and item.get("kind") not in ("task", ""):
        dropped.append({"title": node["title"], "what": f"its link ({(item.get('kind') or '').replace('_', ' ')})"})
    if top and groups.get(item.get("group_id") or ""):
        node["group_key"] = groups[item["group_id"]]
    node["children"] = [_portable(child, by_parent, groups, dropped, False)
                        for child in by_parent.get(item["item_id"], [])]
    return node


# --------------------------------------------------------------------- store
class TemplateStore:
    """The user's templates, one JSON file each in ``folder`` (``~/.papyrus_data/todo_templates``)."""

    def __init__(self, folder: str) -> None:
        self.folder = folder

    def _path(self, template_id: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", template_id)[:80]
        return os.path.join(self.folder, f"{safe}.json")

    def list(self) -> List[Dict[str, Any]]:
        if not os.path.isdir(self.folder):
            return []
        out = []
        for name in sorted(os.listdir(self.folder)):
            if name.endswith(".json"):
                template = self._read(os.path.join(self.folder, name))
                if template is not None:
                    out.append(template)
        return out

    def get(self, template_id: str) -> Optional[Dict[str, Any]]:
        path = self._path(template_id)
        return self._read(path) if os.path.isfile(path) else None

    def save(self, template: Dict[str, Any]) -> Dict[str, Any]:
        template = validate(template)
        os.makedirs(self.folder, exist_ok=True)
        path = self._path(template["id"])
        temp = path + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(template, handle, ensure_ascii=False, indent=2)
        os.replace(temp, path)
        return template

    def delete(self, template_id: str) -> bool:
        path = self._path(template_id)
        if os.path.isfile(path):
            os.remove(path)
            return True
        return False

    @staticmethod
    def _read(path: str) -> Optional[Dict[str, Any]]:
        try:
            with open(path, encoding="utf-8") as handle:
                return validate(json.load(handle))
        except (OSError, ValueError, TypeError):
            return None              # a broken file is skipped, never fatal


__all__ = ["TemplateStore", "count_nodes", "fill", "from_items", "new_id", "to_requests", "validate"]
