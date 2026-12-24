"""Research focuses (★) in .ppack files.

A ``PackContributor`` (listed under "Plugin Data" as "Research focuses"). Focuses are
exported by name, key and type, never by artifact id, because ids differ between
projects. On import an entity focus re-binds to the matching live entity (same
normalised key and type); when the project has no such entity it becomes a concept
focus with the same text, so the Reading list can still match it by meaning.

Reads and writes go through ``ResearchFocusService``; they are a few small queries.
"""
from __future__ import annotations

from typing import Any, Dict, List

from core.db import research_focus_queries as focus_db
from core.models.pack_models import PackItem

FORMAT_VERSION = 1
CATEGORY = "plugin_data"


def _portable_id(focus: Dict[str, Any]) -> str:
    if focus["kind"] == focus_db.KIND_ENTITY:
        return f"entity|{focus.get('entity_type') or ''}|{focus.get('key') or ''}"
    return f"concept|{focus_db.concept_key(focus.get('label') or focus.get('key'))}"


def _display(focus: Dict[str, Any]) -> str:
    kind = focus.get("type_label") or ("Concept" if focus["kind"] == focus_db.KIND_CONCEPT else "Entity")
    return f"★ {focus.get('label') or focus.get('key')} ({kind})"


class ResearchFocusPack:
    contributor_id = "papyrus.research_focus"
    display_name = "Research focuses"

    def __init__(self, focus_service: Any) -> None:
        self.focus_service = focus_service

    def _focuses(self) -> List[Dict[str, Any]]:
        try:
            return self.focus_service.list_focuses()
        except Exception:
            return []

    def get_exportable_items(self) -> List[PackItem]:
        return [PackItem(_portable_id(f), _display(f), CATEGORY, {"contributor": self.contributor_id})
                for f in self._focuses()]

    def export_items(self, item_ids: List[str]) -> dict:
        wanted = set(item_ids or [])
        focuses = []
        for focus in self._focuses():
            if wanted and _portable_id(focus) not in wanted:
                continue
            focuses.append({"kind": focus["kind"], "label": focus.get("label") or "", "key": focus.get("key") or "",
                            "entity_type": focus.get("entity_type") or "", "threshold": focus.get("threshold")})
        return {"version": FORMAT_VERSION, "focuses": focuses}

    def preview_items(self, data: dict) -> List[PackItem]:
        return [PackItem(_portable_id(f), _display(f), CATEGORY, {"contributor": self.contributor_id})
                for f in self._valid(data)]

    def import_items(self, data: dict, item_ids: List[str]) -> bool:
        wanted = set(item_ids or [])
        service = self.focus_service
        db = service.db
        for focus in self._valid(data):
            if wanted and _portable_id(focus) not in wanted:
                continue
            row = None
            if focus["kind"] == focus_db.KIND_ENTITY and db is not None:
                row = service._by_key(db, focus.get("key") or "", focus.get("entity_type") or "")
            if row:
                service.set_entity_focus(row["artifact_id"], True)
            else:
                service.set_concept_focus(focus.get("label") or focus.get("key"), focus.get("threshold"))
        return True

    @staticmethod
    def _valid(data: dict) -> List[Dict[str, Any]]:
        if not isinstance(data, dict) or int(data.get("version") or 0) > FORMAT_VERSION:
            return []
        result = []
        for focus in data.get("focuses") or []:
            if not isinstance(focus, dict) or focus.get("kind") not in (focus_db.KIND_ENTITY, focus_db.KIND_CONCEPT):
                continue
            label = " ".join(str(focus.get("label") or focus.get("key") or "").split())[:focus_db.MAX_LABEL_CHARS]
            if label:
                threshold = focus.get("threshold")
                threshold = float(threshold) if isinstance(threshold, (int, float)) and 0 < threshold <= 1 else None
                result.append({**focus, "label": label, "threshold": threshold})
        return result
