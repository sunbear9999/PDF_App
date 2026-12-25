"""TodoService: the project's To-do lists, for the dock, every add point, blueprints and plugins.

Lists live in the project database (migration 7). Every project gets one default list,
"Research", the first time anything asks for lists. The **active list** (where quick adds
go) is remembered in project metadata.

Every method touches the project database: call it off the Qt thread
(``ArtifactTaskRunner(service_name="todo_service")``). Every write is undoable
(``undo``) and announced on ``EventBus.todo_changed`` after it commits.
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from core.db import todo_queries as q
from core.models import todo_models as m
from core.registries.todo_registry import TodoRegistry, get_todo_registry
from core.services.todo import exporting, items, routing
from core.services.todo.store import TodoStore

STATE_KEY = "todo_state_v1"
DEFAULT_LIST_TITLE = "Research"
MAX_LISTS = 100
DEFAULT_SETTINGS = {"routes": {}, "auto_complete_parents": False, "hide_empty_groups": True}
LIST_SETTINGS = ("routes", "auto_complete_parents", "hide_empty_groups")


class TodoService:
    manages_project_locks = True

    def __init__(self, project_manager: Any = None, bus: Any = None,
                 registry: Optional[TodoRegistry] = None, scratchpads: Any = None) -> None:
        self.project_manager = project_manager
        self.scratchpads = scratchpads          # ScratchpadService, for the one-time "To find" import
        self.registry = registry or get_todo_registry()
        self.store = TodoStore(project_manager, bus)

    @property
    def db(self):
        """The project's intelligence DB facade (``ArtifactTaskRunner`` binds results to it)."""
        return getattr(self.project_manager, "db_intelligence", None)

    # ------------------------------------------------------------------ lists
    def lists(self, include_archived: bool = False) -> List[Dict[str, Any]]:
        self.ensure_default_list()
        where = "1=1" if include_archived else "archived=0"
        rows = self.store.read("todo_lists", where)
        counts = self._open_counts()
        return [dict(row, open_count=counts.get(row["list_id"], 0)) for row in rows]

    def ensure_default_list(self) -> str:
        with self.project_manager.db_lock:
            rows = q.select(self.store.conn, "todo_lists", "archived=0")
            if rows:
                return rows[0]["list_id"]
            with self.store.write("Create list", journal=False) as change:
                return self._new_list(change, DEFAULT_LIST_TITLE)["list_id"]

    def create_list(self, title: str) -> Dict[str, Any]:
        with self.store.write("Create list") as change:
            count = change.conn.execute("SELECT COUNT(*) FROM todo_lists").fetchone()[0]
            if count >= MAX_LISTS:
                raise ValueError(f"A project can hold at most {MAX_LISTS} lists; archive or delete one first.")
            row = self._new_list(change, title)
        return dict(row, undo_token=change.token)

    def rename_list(self, list_id: str, title: str) -> Dict[str, Any]:
        return self._edit_list(list_id, "Rename list", title=routing.clean_title(title))

    def archive_list(self, list_id: str, archived: bool = True) -> Dict[str, Any]:
        result = self._edit_list(list_id, "Archive list" if archived else "Restore list", archived=int(archived))
        if archived and self.active_list_id() == list_id:
            self.set_active_list("")
        return result

    def delete_list(self, list_id: str) -> Dict[str, Any]:
        with self.store.write("Delete list") as change:
            change.remove("todo_items", [r["item_id"] for r in q.select(
                change.conn, "todo_items", "list_id=? AND parent_id IS NULL", (list_id,))])
            change.remove("todo_groups", [r["group_id"] for r in q.select(
                change.conn, "todo_groups", "list_id=?", (list_id,))])
            change.remove("todo_lists", [list_id])
        if self.active_list_id() == list_id:
            self.set_active_list("")
        return {"undo_token": change.token}

    def list_settings(self, list_id: str) -> Dict[str, Any]:
        row = self._list(list_id)
        return {**DEFAULT_SETTINGS, **(row.get("settings") or {})}

    def update_list_settings(self, list_id: str, **settings: Any) -> Dict[str, Any]:
        unknown = set(settings) - set(LIST_SETTINGS)
        if unknown:
            raise ValueError(f"Unknown list settings: {', '.join(sorted(unknown))}.")
        merged = {**self.list_settings(list_id), **settings}
        return self._edit_list(list_id, "Change list settings", settings=merged)

    def active_list_id(self) -> str:
        state = self._state()
        live = {row["list_id"] for row in self.store.read("todo_lists", "archived=0")}
        active = state.get("active_list_id") or ""
        return active if active in live else self.ensure_default_list()

    def set_active_list(self, list_id: str) -> str:
        state = self._state()
        state["active_list_id"] = list_id or ""
        self._save_state(state)
        return self.active_list_id()

    # ----------------------------------------------------------------- groups
    def create_group(self, list_id: str, title: str, icon: str = "") -> Dict[str, Any]:
        with self.store.write("Create group") as change:
            self._list(list_id)
            row = change.save("todo_groups", {
                "group_id": routing.new_id(), "list_id": list_id, "group_key": None,
                "title": routing.clean_title(title), "icon": str(icon or "")[:32],
                "position": routing._next_group_position(change, list_id), "collapsed": 0, "created_at": q.now()})
        return dict(row, undo_token=change.token)

    def update_group(self, group_id: str, *, title: Optional[str] = None, icon: Optional[str] = None,
                     collapsed: Optional[bool] = None) -> Dict[str, Any]:
        journal = title is not None or icon is not None
        with self.store.write("Edit group", journal=journal) as change:
            row = self._group(change, group_id)
            if title is not None:
                row["title"] = routing.clean_title(title)
            if icon is not None:
                row["icon"] = str(icon or "")[:32]
            if collapsed is not None:
                row["collapsed"] = int(bool(collapsed))
            change.save("todo_groups", row)
        return dict(row, undo_token=change.token)

    def move_group(self, group_id: str, index: int) -> Dict[str, Any]:
        with self.store.write("Move group") as change:
            row = self._group(change, group_id)
            groups = [g for g in q.select(change.conn, "todo_groups", "list_id=?", (row["list_id"],))
                      if g["group_id"] != group_id]
            groups.insert(max(0, min(int(index), len(groups))), row)
            for position, group in enumerate(groups):
                if group["position"] != position:
                    group["position"] = position
                    change.save("todo_groups", group)
        return {"undo_token": change.token}

    def delete_group(self, group_id: str) -> Dict[str, Any]:
        """Delete a group; its items move to the top of the list (ungrouped), never lost."""
        with self.store.write("Delete group") as change:
            row = self._group(change, group_id)
            for item in q.select(change.conn, "todo_items", "group_id=? AND parent_id IS NULL", (group_id,)):
                items.place(change, item["item_id"], group_id=None)
            change.remove("todo_groups", [group_id])
        return {"list_id": row["list_id"], "undo_token": change.token}

    # ------------------------------------------------------------------ reads
    def tree(self, list_id: str = "") -> Dict[str, Any]:
        """One list: its row and settings, its groups (with open counts) and all its items."""
        list_id = list_id or self.active_list_id()
        row = self._list(list_id)
        groups = self.store.read("todo_groups", "list_id=?", (list_id,))
        rows = self.store.read("todo_items", "list_id=?", (list_id,), order="parent_id IS NOT NULL, position, rowid")
        open_by_group: Dict[Optional[str], int] = {}
        for item in rows:
            if item["status"] in m.OPEN_STATUSES:
                open_by_group[item.get("group_id")] = open_by_group.get(item.get("group_id"), 0) + 1
        groups = [dict(g, open_count=open_by_group.get(g["group_id"], 0),
                       item_count=sum(1 for i in rows if i.get("group_id") == g["group_id"])) for g in groups]
        settings = {**DEFAULT_SETTINGS, **(row.get("settings") or {})}
        return {"list": dict(row, settings=settings), "groups": groups, "items": rows,
                "undo": self.store.last_undo()}

    def get_item(self, item_id: str) -> Optional[Dict[str, Any]]:
        rows = self.store.read("todo_items", "item_id=?", (item_id,))
        return rows[0] if rows else None

    def now_view(self, list_id: str = "", today: Optional[str] = None) -> List[Dict[str, Any]]:
        """Open items that are ongoing, prioritised or due by today, with their group and list."""
        today = today or date.today().isoformat()
        where = ("status IN ('todo','ongoing','waiting') AND (status='ongoing' OR priority>0 "
                 "OR (due IS NOT NULL AND due<=?))")
        params: List[Any] = [today]
        if list_id:
            where += " AND list_id=?"
            params.append(list_id)
        rows = self.store.read("todo_items", where, params,
                               order="status='ongoing' DESC, priority DESC, due IS NULL, due, position")
        return self._with_context(rows)

    def for_source(self, source_id: str = "", path: str = "") -> List[Dict[str, Any]]:
        """Items linked to one source (by id, or by the open file's path), across live lists."""
        source_id = source_id or self._source_for_path(path)
        if not source_id:
            return []
        rows = self.store.read("todo_items", "source_id=? AND list_id IN "
                               "(SELECT list_id FROM todo_lists WHERE archived=0)", (source_id,),
                               order="status IN ('done','dropped'), list_id, position")
        return self._with_context(rows)

    def find_linked(self, kind: str, ref: str) -> Optional[Dict[str, Any]]:
        spec = routing.kind_spec(self.registry, kind)
        key = routing.dedupe_key(spec, {"ref": ref})
        with self.project_manager.db_lock:
            return q.find_duplicate(self.store.conn, spec.kind, key) if key else None

    # ----------------------------------------------------------------- writes
    def add(self, request: Any) -> Dict[str, Any]:
        """Add one item (with children/steps). Returns a ``TodoAddResult`` dict."""
        request = self._resolve_paths(m.TodoAddRequest.from_dict(request))
        active = self.active_list_id()
        with self.store.write(f"Add “{routing.clean_title(request.title)[:40]}”") as change:
            result = routing.add(change, self.registry, request, active)
        return dict(replace(result, undo_token=change.token).as_dict(), active_list_id=active)

    def import_items(self, requests: Sequence[Any], *, list_id: str = "", origin: Optional[Dict] = None) -> Dict[str, Any]:
        """Add many items in one undoable step (plugins, templates, the scratchpad import)."""
        active = list_id or self.active_list_id()
        results = []
        with self.store.write(f"Import {len(requests)} to-dos") as change:
            for raw in requests:
                request = self._resolve_paths(m.TodoAddRequest.from_dict(raw))
                if origin:
                    request.origin = {**origin, **request.origin}
                results.append(routing.add(change, self.registry, request, active).as_dict())
        added = sum(1 for r in results if r["status"] == m.ADDED)
        return {"added": added, "skipped": len(results) - added, "results": results, "undo_token": change.token}

    def import_missing_works(self, requests: Sequence[Any], origin: Optional[Dict] = None) -> Dict[str, Any]:
        """Import "Sources to find", skipping works already in the project (Citations → cited works)."""
        from core.services.todo.detection import missing_works
        wanted = missing_works(self, [dict(r) for r in requests])
        result = self.import_items(wanted, origin=origin) if wanted else {"added": 0, "skipped": 0, "results": []}
        return dict(result, in_project=len(requests) - len(wanted))

    def create_item(self, title: str, *, list_id: str = "", group_id: Optional[str] = None,
                    parent_id: str = "", after_id: str = "") -> Dict[str, Any]:
        """A new manual task, after ``after_id`` when given (Enter in the outline)."""
        list_id = list_id or self.active_list_id()
        with self.store.write("New to-do") as change:
            request = m.TodoAddRequest(title=title)
            parent = items.get(change, parent_id) if parent_id else None
            row_group = parent["group_id"] if parent else group_id
            ids = routing.insert_tree(change, self.registry, request, parent["list_id"] if parent else list_id,
                                      row_group, parent_id or None)
            if after_id:
                anchor = items.get(change, after_id)
                peers = items.siblings(change, anchor)
                index = next((i for i, p in enumerate(peers) if p["item_id"] == after_id), len(peers) - 1) + 1
                items.place(change, ids[0], parent_id=anchor.get("parent_id"), group_id=anchor.get("group_id"),
                            list_id=anchor["list_id"], index=index)
        return {"item_id": ids[0], "undo_token": change.token}

    def update_item(self, item_id: str, **fields: Any) -> Dict[str, Any]:
        with self.store.write("Edit to-do") as change:
            row = items.update(change, item_id, fields)
        return dict(row, undo_token=change.token)

    def set_status(self, item_ids: Sequence[str], status: str, *, reason: str = "",
                   cascade: bool = False) -> Dict[str, Any]:
        """Change status. Closing the last open child offers its parent (``parent_offers``)
        unless the list completes parents automatically."""
        with self.store.write(f"Mark {status}") as change:
            auto = self._auto_parent(change, item_ids)
            items.set_status(change, item_ids, status, reason=reason, cascade=cascade, auto_parent=auto)
        return {"undo_token": change.token, "parent_offers": list(change.parent_offers),
                "completed": list(change.completed)}

    def open_children(self, item_id: str) -> int:
        with self.project_manager.db_lock:
            ids = q.subtree_ids(self.store.conn, [item_id])[1:]
            return sum(1 for r in q.by_ids(self.store.conn, "todo_items", ids) if r["status"] in m.OPEN_STATUSES)

    def move(self, item_id: str, *, list_id: Optional[str] = None, group_id: Any = ...,
             parent_id: Any = ..., index: Optional[int] = None) -> Dict[str, Any]:
        with self.store.write("Move to-do") as change:
            items.place(change, item_id, list_id=list_id, group_id=group_id, parent_id=parent_id, index=index)
        return {"undo_token": change.token}

    def indent(self, item_id: str) -> Dict[str, Any]:
        return self._run("Indent", items.indent, item_id)

    def outdent(self, item_id: str) -> Dict[str, Any]:
        return self._run("Outdent", items.outdent, item_id)

    def shift(self, item_id: str, step: int) -> Dict[str, Any]:
        return self._run("Move", items.shift, item_id, step)

    def split(self, item_id: str, lines: Sequence[str]) -> Dict[str, Any]:
        with self.store.write("Split into steps") as change:
            ids = items.split(change, item_id, lines)
        return {"item_ids": ids, "undo_token": change.token}

    def delete_items(self, item_ids: Sequence[str]) -> Dict[str, Any]:
        with self.store.write("Delete to-do" if len(item_ids) == 1 else f"Delete {len(item_ids)} to-dos") as change:
            items.remove(change, item_ids)
        return {"undo_token": change.token}

    def suggest_done(self, item_ids: Sequence[str], reason: str, evidence: Optional[Dict] = None) -> List[str]:
        """Mark items "looks done" (never ticks them). Used by completion detectors."""
        with self.store.write("Suggest done", journal=False) as change:
            items.suggest_done(change, item_ids, reason, evidence)
        return list(change.suggested)

    def resolve_linked(self, kind: str, ref: str, reason: str, evidence: Optional[Dict] = None) -> Dict[str, Any]:
        """A linked thing was dealt with elsewhere (a merge decided, a source imported…).

        The kind's completion policy decides: ``auto`` ticks its open items (undoable),
        ``suggest`` marks them "looks done", ``none`` leaves them alone.
        """
        spec = routing.kind_spec(self.registry, kind)
        key = routing.dedupe_key(spec, {"ref": ref})
        if not key or spec.completion not in ("auto", "suggest") or self.project_manager is None:
            return {"action": "none", "item_ids": []}
        with self.project_manager.db_lock:
            ids = [r["item_id"] for r in q.find_linked_open(self.store.conn, spec.kind, key)]
        if not ids:
            return {"action": "none", "item_ids": []}
        if spec.completion == "suggest":
            return {"action": "suggested", "item_ids": self.suggest_done(ids, reason, evidence)}
        with self.store.write(f"Done: {reason[:40]}") as change:
            items.set_status(change, ids, "done", reason=reason, auto_parent=self._auto_parent(change, ids))
        return {"action": "done", "item_ids": ids, "undo_token": change.token,
                "parent_offers": list(change.parent_offers)}

    def dismiss_suggestion(self, item_ids: Sequence[str]) -> Dict[str, Any]:
        with self.store.write("Dismiss suggestion") as change:
            items.clear_suggestion(change, item_ids)
        return {"undo_token": change.token}

    def undo(self, token: str = "") -> Dict[str, Any]:
        change = self.store.undo(token)
        return {"label": change.label, "list_ids": sorted(change.lists)}

    # ------------------------------------------------------------- bridges
    def export_markdown(self, list_id: str = "") -> str:
        return exporting.to_markdown(self.tree(list_id))

    def scratchpad_import_offer(self, scratchpad_text: Optional[str] = None) -> int:
        """How many ``☐`` lines the old "To find" pad holds, while the one-time offer is open."""
        if self._state().get("to_find_import_offered"):
            return 0
        text = self._to_find_text() if scratchpad_text is None else scratchpad_text
        return len(exporting.scratch_lines_to_requests(text))

    def import_scratchpad(self, scratchpad_text: Optional[str] = None, accept: bool = True) -> Dict[str, Any]:
        """Import the pad's ``☐`` lines under Sources to find (the pad itself is untouched).
        Either answer closes the one-time offer; the dock's menu can still import later."""
        state = self._state()
        state["to_find_import_offered"] = True
        self._save_state(state)
        if not accept:
            return {"added": 0, "skipped": 0}
        text = self._to_find_text() if scratchpad_text is None else scratchpad_text
        return self.import_items(exporting.scratch_lines_to_requests(text),
                                 origin={"action": "import_scratchpad", "label": "Imported from the To find scratchpad"})

    def _to_find_text(self) -> str:
        pads = self.scratchpads
        if pads is None:
            return ""
        pad = next((p for p in pads.list_pads() if p.get("app_key") == exporting.TO_FIND_KEY), None)
        return ((pads.get_pad(pad["id"]) or {}).get("text") or "") if pad else ""

    # ------------------------------------------------------------- helpers
    def _source_for_path(self, path: str) -> str:
        lookup = getattr(self.project_manager, "get_source_record_by_path", None)
        if not path or lookup is None:
            return ""
        with self.project_manager.db_lock:
            record = lookup(path)
        return str((record or {}).get("id") or "")

    def _resolve_paths(self, request: m.TodoAddRequest) -> m.TodoAddRequest:
        """A link that names only the open file's ``path`` gets its ``source_id`` (For this source needs it)."""
        link = request.link or {}
        if link.get("path") and not link.get("source_id"):
            source_id = self._source_for_path(str(link["path"]))
            if source_id:
                request.link = {**link, "source_id": source_id}
        request.children = [self._resolve_paths(child) for child in request.children]
        return request

    def _run(self, label: str, fn, *args) -> Dict[str, Any]:
        with self.store.write(label) as change:
            fn(change, *args)
        return {"undo_token": change.token}

    def _auto_parent(self, change, item_ids: Sequence[str]) -> bool:
        rows = q.by_ids(change.conn, "todo_items", list(item_ids)[:1])
        if not rows:
            return False
        lst = q.by_ids(change.conn, "todo_lists", [rows[0]["list_id"]])
        return bool(lst and (lst[0].get("settings") or {}).get("auto_complete_parents"))

    def _new_list(self, change, title: str) -> Dict[str, Any]:
        row = change.conn.execute("SELECT MAX(position) FROM todo_lists").fetchone()
        return change.save("todo_lists", {
            "list_id": routing.new_id(), "title": routing.clean_title(title),
            "position": int(row[0] if row and row[0] is not None else -1) + 1, "archived": 0,
            "settings": dict(DEFAULT_SETTINGS), "created_at": q.now(), "updated_at": q.now()})

    def _edit_list(self, list_id: str, label: str, **fields: Any) -> Dict[str, Any]:
        with self.store.write(label) as change:
            rows = q.by_ids(change.conn, "todo_lists", [list_id])
            if not rows:
                raise ValueError("That to-do list no longer exists.")
            row = dict(rows[0], **fields)
            change.save("todo_lists", row)
        return dict(row, undo_token=change.token)

    def _list(self, list_id: str) -> Dict[str, Any]:
        rows = self.store.read("todo_lists", "list_id=?", (list_id,))
        if not rows:
            raise ValueError("That to-do list no longer exists.")
        return rows[0]

    @staticmethod
    def _group(change, group_id: str) -> Dict[str, Any]:
        rows = q.by_ids(change.conn, "todo_groups", [group_id])
        if not rows:
            raise ValueError("That group no longer exists.")
        return rows[0]

    def _open_counts(self) -> Dict[str, int]:
        with self.project_manager.db_lock:
            return dict(self.store.conn.execute(
                "SELECT list_id, COUNT(*) FROM todo_items WHERE status IN ('todo','ongoing','waiting') "
                "GROUP BY list_id").fetchall())

    def _with_context(self, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Add ``group_title``/``group_icon``/``list_title`` so flat views can show a group pill."""
        groups = {g["group_id"]: g for g in self.store.read("todo_groups")}
        lists = {row["list_id"]: row for row in self.store.read("todo_lists")}
        out = []
        for row in rows:
            group = groups.get(row.get("group_id")) or {}
            out.append(dict(row, group_title=group.get("title", ""), group_icon=group.get("icon", ""),
                            list_title=(lists.get(row["list_id"]) or {}).get("title", "")))
        return out

    def _state(self) -> Dict[str, Any]:
        try:
            state = json.loads(self.project_manager.get_metadata(STATE_KEY, "") or "{}")
        except (TypeError, ValueError):
            state = {}
        return state if isinstance(state, dict) else {}

    def _save_state(self, state: Dict[str, Any]) -> None:
        with self.project_manager.db_lock:
            self.project_manager.set_metadata(STATE_KEY, json.dumps(state))
