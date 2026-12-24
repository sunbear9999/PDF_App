"""To-do shared contracts: what an add point sends and what it gets back.

Items, groups and lists travel as plain dicts (``core.db.todo_queries`` decodes their
JSON columns), so they cross threads and reach plugins without Qt or ORM objects.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

STATUSES = ("todo", "ongoing", "waiting", "done", "dropped")
OPEN_STATUSES = ("todo", "ongoing", "waiting")
CLOSED_STATUSES = ("done", "dropped")
PRIORITIES = (0, 1, 2)            # none, !, !!
MAX_TITLE_CHARS = 300
MAX_NOTE_CHARS = 20_000
MAX_TAGS = 20
MAX_CHILDREN = 500

# Add results
ADDED, DUPLICATE, NOTE_APPENDED, HAS_NEW, CHILDREN_ADDED = (
    "added", "duplicate", "note_appended", "has_new", "children_added")


@dataclass
class TodoAddRequest:
    """One "Add to To-do": title and link built by the add point; group and list are routed."""

    title: str
    kind: str = "task"
    note: str = ""
    link: Dict[str, Any] = field(default_factory=dict)
    widget: Dict[str, Any] = field(default_factory=dict)
    command: str = ""
    group_key: Optional[str] = None      # None = the kind's default group
    list_id: str = ""                    # "" = the active list
    group_id: str = ""                   # an exact group (a user's own group); wins over routing
    parent_id: str = ""
    status: str = "todo"
    priority: int = 0
    due: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    origin: Dict[str, Any] = field(default_factory=dict)
    children: List["TodoAddRequest"] = field(default_factory=list)
    append_new_children: bool = False    # re-add of a container: add only the new children
    steps: List[str] = field(default_factory=list)  # quick-add sub-steps, one per line

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TodoAddRequest":
        if isinstance(data, cls):
            return data
        known = {name for name in cls.__dataclass_fields__}
        values = {key: value for key, value in dict(data or {}).items() if key in known}
        values["children"] = [cls.from_dict(child) for child in values.get("children") or []]
        if not str(values.get("title") or "").strip():
            raise ValueError("A to-do needs a title.")
        return cls(**values)


@dataclass(frozen=True)
class TodoAddResult:
    """What happened. ``item_id`` is the new or existing item; ``list_id`` is where it lives."""

    status: str
    item_id: str
    list_id: str
    group_id: Optional[str]
    group_title: str
    list_title: str
    added_ids: Tuple[str, ...] = ()
    new_children: int = 0          # HAS_NEW: children of the request not yet under the item
    item_status: str = "todo"      # the item's status (a duplicate may already be done)
    undo_token: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}
