"""Mark entities and concepts as research focuses (★), and read them back resolved.

Focuses are explicit user decisions (``core/db/research_focus_queries.py``):
nothing is tagged automatically. An entity focus follows its entity through
merges (artifact aliases) and rebuilds (same key and type); one whose entity is
gone is reported as ``missing`` rather than silently dropped.

Starring a word or phrase that names an existing entity focuses that entity.
Otherwise it becomes a *concept focus* and is declared as a Concept entity
(``UserEntityService``, injected as ``user_entities``), so every occurrence is
found as a mention; once the Entities stage has run, the concept focus binds to
that entity and behaves as an entity focus. Until then concept focuses are
indexed by meaning beside entity names (``EntityIndexService`` item source) so
the Reading list can match them.

All methods touch the project database: call them off the Qt thread
(``ArtifactTaskRunner(service_name="research_focus_service")``). Changes emit
``IntelligenceEvent.RESEARCH_FOCUS_CHANGED``.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from core.db import research_focus_queries as focus_db
from core.events.domains.intelligence_events import IntelligenceEvent, ResearchFocusPayload
from core.models.entity_categories import type_label
from core.services.intelligence.entities.publish import canonical_entity_id
from core.services.intelligence.entity_extractor import normalize_key

CONCEPT_TYPE = "CONCEPT_FOCUS"
DECLARED_TYPE = "CONCEPT"            # the entity type a starred concept is declared as
_LIVE = {"unreviewed", "verified", "corrected"}


class ResearchFocusService:
    manages_project_locks = True        # each statement locks itself; writes take both locks

    def __init__(self, project_manager: Any = None, user_entities: Any = None) -> None:
        self.project_manager = project_manager
        self.user_entities = user_entities

    @property
    def db(self):
        return getattr(self.project_manager, "db_intelligence", None)

    # ---------------------------------------------------------------- reads
    def list_focuses(self) -> List[Dict[str, Any]]:
        """Every focus, entity focuses resolved to their current entity (retargeted after merges)."""
        db = self.db
        if db is None or not db._conn:
            return []
        result, seen = [], set()
        for focus in focus_db.list_focuses(db._conn):
            if focus["kind"] == focus_db.KIND_ENTITY:
                focus = self._resolve(db, focus)
                if focus["entity_id"] and focus["entity_id"] in seen:
                    continue                    # two focused entities were merged into one
                seen.add(focus["entity_id"])
            else:
                bound = self._bind(db, focus)
                if bound is None:
                    focus.update(entity_id="", type_label="Concept", missing=False)
                elif bound["entity_id"] in seen:
                    continue
                else:
                    focus = bound
                    seen.add(focus["entity_id"])
            result.append(focus)
        return result

    def _bind(self, db, focus: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The concept focus as an entity focus, when its declared Concept entity now exists."""
        row = self._by_key(db, normalize_key(focus["label"], DECLARED_TYPE), DECLARED_TYPE)
        if row is None:
            return None
        meta = row.get("metadata") or {}
        with db._write_lock, self.project_manager.db_lock:
            if focus_db.find_entity_focus(db._conn, row["artifact_id"]):
                focus_db.delete_focus(db._conn, focus["rule_id"])      # already focused another way
            else:
                focus_db.bind_concept(db._conn, focus["rule_id"], row["artifact_id"],
                                      row.get("normalized_key") or "", meta.get("entity_type") or "")
            db._conn.commit()
        return {**focus, "kind": focus_db.KIND_ENTITY, "entity_id": row["artifact_id"], "missing": False,
                "target_artifact_id": row["artifact_id"], "entity_type": meta.get("entity_type") or "",
                "key": row.get("normalized_key") or "", "type_label": type_label(meta.get("entity_type")),
                "label": row.get("exact_text") or focus["label"]}

    def focused_entity_ids(self) -> Set[str]:
        return {f["entity_id"] for f in self.list_focuses() if f["kind"] == focus_db.KIND_ENTITY and f["entity_id"]}

    def is_focus(self, artifact_ids) -> Dict[str, bool]:
        focused = self.focused_entity_ids()
        return {identity: identity in focused for identity in artifact_ids or []}

    def concept_items(self, db=None) -> Dict[str, Any]:
        """Item source for the entity index: concept focuses indexed by meaning."""
        db = db or self.db
        if db is None or not db._conn:
            return {}
        return {f"concept:{f['rule_id']}": (f["label"], {"kind": "concept", "entity_type": CONCEPT_TYPE, "label": f["label"]})
                for f in focus_db.list_focuses(db._conn) if f["kind"] == focus_db.KIND_CONCEPT and f["label"]}

    def _resolve(self, db, focus: Dict[str, Any]) -> Dict[str, Any]:
        target = focus["target_artifact_id"]
        current = db.resolve_current_artifact_id(target) or target
        row = db.get_artifact(current)
        if not self._live(row):
            row = self._by_key(db, focus["key"], focus["entity_type"])
            current = row["artifact_id"] if row else ""
        if current and current != target:
            with db._write_lock, self.project_manager.db_lock:
                focus_db.retarget(db._conn, focus["rule_id"], current)
                db._conn.commit()
        focus.update(entity_id=current, missing=not current, type_label=type_label(focus["entity_type"]),
                     label=(row or {}).get("exact_text") or focus["label"])
        return focus

    @staticmethod
    def _live(row) -> bool:
        return bool(row and row.get("artifact_type") == "entity" and row.get("status") == "complete"
                    and row.get("review_state") in _LIVE)

    def _by_key(self, db, key: str, entity_type: str) -> Optional[Dict[str, Any]]:
        """The live canonical entity for (key, type): its stable id, a row stored under that
        key, or one whose current mentions carry the key (rebuilt under another id)."""
        if not key:
            return None
        ids = [canonical_entity_id(entity_type, key)]
        ids += [r[0] for r in db._conn.execute(
            "SELECT artifact_id FROM intelligence_artifacts WHERE artifact_type='entity' AND source_id IS NULL "
            "AND storage_ref_id=?", (f"{entity_type}|{key}",)).fetchall()]
        ids += [candidate["artifact_id"] for candidate in db.entities_with_keys({key})]
        for identity in dict.fromkeys(ids):
            row = db.get_artifact(db.resolve_current_artifact_id(identity) or identity)
            if self._live(row) and (row.get("metadata") or {}).get("entity_type") == entity_type:
                return row
        return None

    # --------------------------------------------------------------- writes
    def set_entity_focus(self, artifact_id: str, focused: bool = True) -> Dict[str, Any]:
        """Mark (or unmark) an entity as a research focus. Its type is never changed."""
        db = self._require_db()
        current = db.resolve_current_artifact_id(artifact_id) or artifact_id
        row = db.get_artifact(current)
        if not self._live(row):
            raise ValueError("That entity no longer exists; refresh and choose it again.")
        meta = row.get("metadata") or {}
        if not focused:
            self.list_focuses()                 # retarget focuses on merged-away ids first
        with db._write_lock, self.project_manager.db_lock:
            existing = focus_db.find_entity_focus(db._conn, current)
            if focused and not existing:
                focus_db.add_entity_focus(db._conn, current, row.get("normalized_key") or "",
                                          meta.get("entity_type") or "", row.get("exact_text") or "")
            elif not focused:
                focus_db.delete_entity_focuses(db._conn, current)
            db._conn.commit()
        self._changed(current)
        return {"artifact_id": current, "focused": focused, "label": row.get("exact_text") or ""}

    def set_entity_focuses(self, artifact_ids, focused: bool = True) -> Dict[str, Any]:
        """Mark or unmark several entities; ones that no longer exist are reported, not fatal."""
        done, missing = [], []
        for identity in list(artifact_ids or []):
            try:
                done.append(self.set_entity_focus(identity, focused))
            except ValueError:
                missing.append(identity)
        return {"focused": focused, "changed": done, "missing": missing}

    def set_concept_focus(self, text: str, threshold: Optional[float] = None) -> Dict[str, Any]:
        """Star a word or phrase: the entity it names, or a new Concept entity found wherever it is written."""
        label = " ".join(str(text or "").split())
        if not label or len(label) > focus_db.MAX_LABEL_CHARS:
            raise ValueError(f"A research focus is a word or phrase of up to {focus_db.MAX_LABEL_CHARS} characters.")
        db = self._require_db()
        named = focus_db.entities_named(db._conn, label)
        if named:
            done = self.set_entity_focus(named[0], True)
            return {**done, "rule_id": "", "entity": True}
        with db._write_lock, self.project_manager.db_lock:
            rule_id = focus_db.add_concept_focus(db._conn, label, threshold)
            db._conn.commit()
        declared = self._declare(label)
        self._changed(rule_id)
        return {"rule_id": rule_id, "label": label, "entity": False, **declared}

    def _declare(self, label: str) -> Dict[str, Any]:
        """Declare the concept as an entity so its mentions are found; a refusal leaves a plain concept focus."""
        if self.user_entities is None:
            return {"declared": False}
        try:
            result = self.user_entities.declare_entity(label, DECLARED_TYPE)
        except ValueError as error:
            return {"declared": False, "declare_problem": str(error)}
        return {"declared": True, "sources": result.get("sources", 0), "queued": result.get("queued", 0)}

    def clear_focus(self, rule_id: str) -> Dict[str, Any]:
        db = self._require_db()
        with db._write_lock, self.project_manager.db_lock:
            removed = focus_db.delete_focus(db._conn, rule_id)
            db._conn.commit()
        self._changed(rule_id)
        return {"rule_id": rule_id, "removed": bool(removed)}

    # ------------------------------------------------------------- plumbing
    def _require_db(self):
        db = self.db
        if db is None or not db._conn:
            raise ValueError("Open a project first.")
        return db

    def _changed(self, identity: str) -> None:
        signal = getattr(getattr(self.project_manager, "bus", None), "intelligence_state_changed", None)
        if signal is not None:
            signal.emit(IntelligenceEvent.RESEARCH_FOCUS_CHANGED, ResearchFocusPayload(identity))
