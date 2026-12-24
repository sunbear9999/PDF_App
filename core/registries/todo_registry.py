"""To-do registry: item kinds, groups and starter-plan templates.

A **group** is a collapsible header with a stable ``key`` (``sources_to_find``). Adds are
routed by key, so renaming or moving a group never breaks routing. A list creates the
row for a registered group the first time something is routed to it.

A **kind** says what an item is about (a citation, an entity, a merge suggestion…):
its default group, icon, how to build the duplicate key from its link, which source it
belongs to (for the "For this source" view), whether a re-add of a container should diff
its children, and how completion is detected. Built-ins live in
``core.registries.todo_builtins``; plugins add theirs through ``api.todo``.

Backend-safe: no Qt.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

COMPLETION_NONE, COMPLETION_SUGGEST, COMPLETION_AUTO = "none", "suggest", "auto"


@dataclass(frozen=True)
class TodoGroupSpec:
    key: str
    label: str
    icon: str = ""
    order: int = 500
    collapsed: bool = False
    description: str = ""
    plugin_id: Optional[str] = None


def _ref_key(link: Dict[str, Any]) -> str:
    return str(link.get("ref") or "").strip()


def _link_source(link: Dict[str, Any]) -> Optional[str]:
    value = link.get("source_id")
    return str(value) if value else None


@dataclass(frozen=True)
class TodoKindSpec:
    kind: str
    label: str
    group: str = ""
    icon: str = ""
    dedupe: Callable[[Dict[str, Any]], str] = _ref_key
    """Link → duplicate key ("" = never a duplicate). Defaults to ``link['ref']``."""
    source_of: Callable[[Dict[str, Any]], Optional[str]] = _link_source
    container: bool = False
    """A re-add diffs the request's children against the existing item's children."""
    completion: str = COMPLETION_NONE
    widget_type: str = ""
    description: str = ""
    plugin_id: Optional[str] = None


@dataclass(frozen=True)
class TodoTemplateSpec:
    """A starter plan. ``build()`` returns the template dict (see ``core.services.todo.templates``);
    built-ins build theirs on demand (the walkthrough plan reads the walkthrough file)."""

    template_id: str
    name: str
    build: Callable[[], Dict[str, Any]]
    description: str = ""
    order: int = 500
    plugin_id: Optional[str] = None


class TodoRegistry:
    """Kinds, groups and templates for the To-do system. One shared instance per process."""

    _instance: Optional["TodoRegistry"] = None
    _instance_lock = threading.Lock()

    def __init__(self) -> None:
        self._groups: Dict[str, TodoGroupSpec] = {}
        self._kinds: Dict[str, TodoKindSpec] = {}
        self._templates: Dict[str, TodoTemplateSpec] = {}
        self._lock = threading.RLock()

    @classmethod
    def get_instance(cls) -> "TodoRegistry":
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls()
                from core.registries.todo_builtins import register_builtins
                register_builtins(cls._instance)
            return cls._instance

    # ----------------------------------------------------------------- groups
    def register_group(self, spec: TodoGroupSpec) -> None:
        if not spec.key or not spec.label:
            raise ValueError("A to-do group needs a key and a label.")
        with self._lock:
            self._groups[spec.key] = spec

    def group(self, key: str) -> Optional[TodoGroupSpec]:
        return self._groups.get(key or "")

    def groups(self) -> List[TodoGroupSpec]:
        return sorted(self._groups.values(), key=lambda spec: (spec.order, spec.label))

    # ------------------------------------------------------------------ kinds
    def register_kind(self, spec: TodoKindSpec) -> None:
        if not spec.kind or not spec.label:
            raise ValueError("A to-do kind needs an id and a label.")
        if spec.completion not in (COMPLETION_NONE, COMPLETION_SUGGEST, COMPLETION_AUTO):
            raise ValueError(f"Unknown completion mode {spec.completion!r}.")
        with self._lock:
            self._kinds[spec.kind] = spec

    def kind(self, kind: str) -> Optional[TodoKindSpec]:
        return self._kinds.get(kind or "")

    def kinds(self) -> List[TodoKindSpec]:
        return sorted(self._kinds.values(), key=lambda spec: spec.label)

    # -------------------------------------------------------------- templates
    def register_template(self, spec: TodoTemplateSpec) -> None:
        if not spec.template_id or not spec.name or not callable(spec.build):
            raise ValueError("A to-do template needs an id, a name and a build function.")
        with self._lock:
            self._templates[spec.template_id] = spec

    def template(self, template_id: str) -> Optional[TodoTemplateSpec]:
        return self._templates.get(template_id or "")

    def templates(self) -> List[TodoTemplateSpec]:
        return sorted(self._templates.values(), key=lambda spec: (spec.order, spec.name))

    # --------------------------------------------------------------- plugins
    def remove_by_plugin(self, plugin_id: str) -> None:
        with self._lock:
            self._groups = {k: v for k, v in self._groups.items() if v.plugin_id != plugin_id}
            self._kinds = {k: v for k, v in self._kinds.items() if v.plugin_id != plugin_id}
            self._templates = {k: v for k, v in self._templates.items() if v.plugin_id != plugin_id}


def get_todo_registry() -> TodoRegistry:
    return TodoRegistry.get_instance()


__all__ = ["COMPLETION_AUTO", "COMPLETION_NONE", "COMPLETION_SUGGEST", "TodoGroupSpec", "TodoKindSpec",
           "TodoRegistry", "TodoTemplateSpec", "get_todo_registry"]
