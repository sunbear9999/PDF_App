"""TodoTemplateService: starter plans for the To-do list ("Start a research plan", "Save as template").

Templates come from three places, listed in this order: built-ins and plugin templates
(``TodoRegistry``), then the user's own (JSON files in ``~/.papyrus_data/todo_templates``,
shared across projects). Applying a template adds its tree to the project's To-do list
in one undoable step. ``.ppack`` export and import use the ``todo_templates`` category
(``pack_handler``).

Every method may touch files or the project database: call it off the Qt thread
(``ArtifactTaskRunner(service_name="todo_template_service")``).
"""
from __future__ import annotations

import json
import os
import zipfile
from typing import Any, Dict, List, Optional

from core.registries.todo_registry import TodoRegistry, get_todo_registry
from core.services.todo import templates as t

FOLDER_NAME = "todo_templates"
PACK_CATEGORY = "todo_templates"
PACK_FILE = "todo_templates/templates.json"


class TodoTemplateService:
    manages_project_locks = True

    def __init__(self, todo_service: Any, folder: str, registry: Optional[TodoRegistry] = None) -> None:
        self.todo_service = todo_service
        self.registry = registry or get_todo_registry()
        self.store = t.TemplateStore(folder)

    @property
    def db(self):
        return getattr(self.todo_service, "db", None)

    @property
    def project_manager(self):
        return getattr(self.todo_service, "project_manager", None)

    # ------------------------------------------------------------------ reads
    def templates(self) -> List[Dict[str, Any]]:
        """Summaries: id, name, description, origin (built-in / plugin / yours), blanks, item count."""
        out = []
        for spec in self.registry.templates():
            origin = f"plugin:{spec.plugin_id}" if spec.plugin_id else "builtin"
            try:
                template = t.validate(spec.build())
            except Exception as exc:                 # a broken plugin or walkthrough file: say so, keep the rest
                out.append({"id": spec.template_id, "name": spec.name, "description": f"Unavailable: {exc}",
                            "origin": origin, "blanks": [], "count": 0, "error": str(exc)})
                continue
            out.append(self._summary(dict(template, id=spec.template_id), origin))
        out.extend(self._summary(template, "user") for template in self.store.list())
        return out

    def template(self, template_id: str) -> Dict[str, Any]:
        spec = self.registry.template(template_id)
        if spec is not None:
            return dict(t.validate(spec.build()), id=spec.template_id)
        template = self.store.get(template_id)
        if template is None:
            raise ValueError("That template no longer exists.")
        return template

    @staticmethod
    def _summary(template: Dict[str, Any], origin: str) -> Dict[str, Any]:
        return {"id": template["id"], "name": template["name"], "description": template.get("description", ""),
                "origin": origin, "blanks": template.get("blanks") or [], "count": t.count_nodes(template["items"]),
                "root": template.get("root", ""), "items": template["items"]}

    # ---------------------------------------------------------------- writes
    def apply_template(self, template_id: str, values: Optional[Dict[str, Any]] = None,
                       list_id: str = "") -> Dict[str, Any]:
        """Add the template's tree to ``list_id`` (default: the active list), in one undoable step."""
        template = self.template(template_id)
        requests = t.to_requests(template, values or {})
        result = self.todo_service.import_items(
            requests, list_id=list_id,
            origin={"action": "template", "template_id": template["id"],
                    "label": f"From the template “{template['name']}”"})
        first = next((r for r in result["results"] if r.get("item_id")), {})
        return dict(result, item_id=first.get("item_id", ""), list_id=first.get("list_id", ""),
                    template_name=template["name"])

    def preview_save(self, item_ids: List[str], list_id: str = "") -> Dict[str, Any]:
        """What "Save as template" would keep, and what it drops (links, live cards)."""
        tree = self.todo_service.tree(list_id)
        groups = {g["group_id"]: g.get("group_key") or "" for g in tree["groups"] if g.get("group_key")}
        nodes, dropped = t.from_items(tree["items"], list(item_ids), groups)
        if not nodes:
            raise ValueError("Select the to-dos to save as a template first.")
        return {"items": nodes, "dropped": dropped, "count": t.count_nodes(nodes)}

    def save_template(self, name: str, item_ids: List[str], list_id: str = "", description: str = "",
                      blanks: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        preview = self.preview_save(item_ids, list_id)
        template = self.store.save({"id": t.new_id(), "name": name, "description": description,
                                    "blanks": blanks or [], "items": preview["items"]})
        return dict(self._summary(template, "user"), dropped=preview["dropped"])

    def import_template(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Save a template given as a dict (plugins, packs); a built-in id becomes a copy."""
        data = dict(data)
        if not data.get("id") or self.registry.template(str(data["id"])) is not None:
            data["id"] = t.new_id()
        return self._summary(self.store.save(data), "user")

    def delete_template(self, template_id: str) -> bool:
        if self.registry.template(template_id) is not None:
            raise ValueError("Built-in and plugin templates cannot be deleted.")
        return self.store.delete(template_id)

    # ------------------------------------------------------------------ packs
    def pack_handler(self):
        """The ``todo_templates`` .ppack category: the user's own templates."""
        from core.services.packs.category_handler import PackCategoryHandler
        return PackCategoryHandler(self._pack_collect, self._pack_write, self._pack_preview, self._pack_apply)

    def _pack_collect(self):
        from core.models.pack_models import PackItem
        return [PackItem(tpl["id"], tpl["name"], PACK_CATEGORY, {"count": t.count_nodes(tpl["items"])})
                for tpl in self.store.list()]

    def _pack_write(self, zf: zipfile.ZipFile, ids: List[str]) -> List[str]:
        chosen = [tpl for tpl in self.store.list() if not ids or tpl["id"] in ids]
        if chosen:
            zf.writestr(PACK_FILE, json.dumps(chosen, ensure_ascii=False, indent=2))
        return [tpl["id"] for tpl in chosen]

    @staticmethod
    def _pack_read(zf: zipfile.ZipFile) -> List[Dict[str, Any]]:
        try:
            data = json.loads(zf.read(PACK_FILE))
        except (KeyError, ValueError):
            return []
        out = []
        for raw in data if isinstance(data, list) else []:
            try:
                out.append(t.validate(raw))
            except ValueError:
                continue                          # one bad template never blocks the rest
        return out

    def _pack_preview(self, zf, ids):
        from core.models.pack_models import PackItem
        return [PackItem(tpl["id"], tpl["name"], PACK_CATEGORY,
                         {"count": t.count_nodes(tpl["items"]), "outline": _outline(tpl["items"])})
                for tpl in self._pack_read(zf) if not ids or tpl["id"] in ids]

    def _pack_apply(self, zf, ids, renames=None) -> int:
        renames = renames or {}
        count = 0
        for tpl in self._pack_read(zf):
            if ids and tpl["id"] not in ids:
                continue
            if renames.get(tpl["id"]):
                tpl["name"] = renames[tpl["id"]]
            self.import_template(tpl)
            count += 1
        return count


def _outline(nodes: List[Dict[str, Any]], depth: int = 0, limit: int = 40) -> str:
    """A short indented outline for import previews."""
    lines: List[str] = []

    def walk(items, level):
        for node in items:
            if len(lines) >= limit:
                return
            lines.append(f"{'  ' * level}- {node['title']}")
            walk(node.get("children") or [], level + 1)
    walk(nodes, depth)
    return "\n".join(lines)


def default_folder(user_data_dir: str = "") -> str:
    base = user_data_dir or os.path.join(os.path.expanduser("~"), ".papyrus_data")
    return os.path.join(base, FOLDER_NAME)


__all__ = ["PACK_CATEGORY", "TodoTemplateService", "default_folder"]
