"""Look a reader's selection up as an entity, and save it as one.

``lookup_selection`` says which current entities a selected name already
belongs to (by its normalised key anywhere in the project, or by an exact
mention in this source) and whether the user declared it. ``declare_entity``
records the user's decision as a ``user_name`` entity rule and queues the
Entities and Entity linking stages for every source that contains the name;
the Entities stage then finds and types each occurrence as declared
(``entities/user_names.py``). ``forget_entity`` removes the decision and
reruns the same sources, which undoes it. All methods read or write the
project database: call them off the Qt thread (``ArtifactTaskRunner`` with
``service_name="user_entity_service"``).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from core.db import research_focus_queries as focus_db
from core.models.entity_categories import type_label
from core.models.intelligence_models import ProcessingStage
from core.services.intelligence.entities import user_names
from core.services.intelligence.entity_extractor import normalize_key

RERUN_STAGES = (ProcessingStage.ENTITIES.value, ProcessingStage.ENTITY_LINKING.value)
_RETIRED_STATES = {"rejected", "superseded"}
MAX_ALIASES_SHOWN = 4
MAX_ALIAS_TARGETS = 12


class UserEntityService:
    manages_project_locks = True       # reads lock per statement; the one write takes both locks itself

    def __init__(self, project_manager: Any, scheduler: Any = None) -> None:
        self.project_manager = project_manager
        self.scheduler = scheduler

    @property
    def db(self):
        return getattr(self.project_manager, "db_intelligence", None)

    # ----------------------------------------------------------------- reads

    def lookup_selection(self, text: str, path: str = "", source_id: str = "") -> Dict[str, Any]:
        name = user_names.clean_name(text)
        source_id = source_id or self._source_id(path)
        result = {"name": name, "source_id": source_id, "entities": [], "declared": None,
                  "problem": user_names.name_problem(name, "UNKNOWN"),
                  "types": [{"id": kind, "label": type_label(kind)} for kind in user_names.DECLARABLE_TYPES]}
        db = self.db
        if db is None or not name:
            return result
        declared = self._declared(name)
        if declared:
            result["declared"] = {"rule_id": declared["rule_id"], "entity_type": declared["entity_type"],
                                  "type_label": type_label(declared["entity_type"])}
        result["entities"] = self._matching_entities(db, name, source_id)
        for entity in result["entities"]:
            focus = focus_db.find_entity_focus(db._conn, entity["artifact_id"])
            entity["focus_rule_id"] = focus["rule_id"] if focus else ""
        concept = focus_db.find_concept_focus(db._conn, name)
        result["concept_focus"] = concept["rule_id"] if concept else ""
        here = {entity["artifact_id"] for entity in result["entities"]}
        result["focus_entities"] = [          # "Add as alias of ▸" targets: starred entities
            {"artifact_id": f["target_artifact_id"], "name": f["label"]} for f in focus_db.list_focuses(db._conn)
            if f["kind"] == focus_db.KIND_ENTITY and f["target_artifact_id"] not in here][:MAX_ALIAS_TARGETS]
        return result

    def _matching_entities(self, db, name: str, source_id: str) -> List[Dict[str, Any]]:
        keys = {normalize_key(name, ""), normalize_key(name, "NORP")}
        ids = [row["artifact_id"] for row in db.entities_with_keys(keys)]
        ids += [identity for identity in db.entities_with_surface(source_id, name) if identity not in ids]
        current = []
        for identity in ids:
            resolved = db.resolve_current_artifact_id(identity) or identity
            if resolved not in current:
                current.append(resolved)
        rows = {row["artifact_id"]: row for row in db.list_artifacts_by_ids(current)}
        found = []
        for identity in current:
            row = rows.get(identity)
            if not row or row.get("artifact_type") != "entity" or row.get("review_state") in _RETIRED_STATES:
                continue
            meta = row.get("metadata") or {}
            found.append({"artifact_id": identity, "name": row.get("exact_text") or "",
                          "entity_type": meta.get("entity_type") or "UNKNOWN",
                          "type_label": type_label(meta.get("entity_type")),
                          "mentions": int(meta.get("mention_count") or 0),
                          "sources": int(meta.get("source_count") or 0),
                          "aliases": list(meta.get("aliases") or [])[:MAX_ALIASES_SHOWN]})
        return found

    # ---------------------------------------------------------------- writes

    def declare_entity(self, name: str, entity_type: str, path: str = "", source_id: str = "") -> Dict[str, Any]:
        name = user_names.clean_name(name)
        problem = user_names.name_problem(name, entity_type)
        if problem:
            raise ValueError(problem)
        db = self._require_db()
        sources = db.sources_containing_text(name)
        origin = source_id or self._source_id(path)
        metadata = {"surface": name, "created_by": "user", "origin_source_id": origin, "source_ids": sources,
                    "declared_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        with db._write_lock, self.project_manager.db_lock:
            for previous in self._all_declared(name):          # one decision per name: a new type replaces it
                db.forget_user_entity(previous["rule_id"])
            rule_id = db.declare_user_entity(entity_type, user_names.folded(name), metadata)
        queued = self._rerun(sources, force=False)
        return {"rule_id": rule_id, "name": name, "entity_type": entity_type, "type_label": type_label(entity_type),
                "sources": len(sources), "queued": queued}

    def forget_entity(self, rule_id: str) -> Dict[str, Any]:
        db = self._require_db()
        row = next((r for r in db.user_entity_names() if r["rule_id"] == rule_id), None)
        if row is None:
            raise ValueError("That saved name no longer exists.")
        surface = (row.get("metadata") or {}).get("surface") or ""
        sources = sorted(set((row.get("metadata") or {}).get("source_ids") or []) | set(db.sources_containing_text(surface)))
        with db._write_lock, self.project_manager.db_lock:
            removed = db.forget_user_entity(rule_id)
        # The digest of a source added after the declaration never held this name: force those reruns.
        return {"removed": removed, "name": surface, "sources": len(sources), "queued": self._rerun(sources, force=True)}

    # -------------------------------------------------------------- aliases
    def entity_aliases(self, artifact_id: str) -> Dict[str, Any]:
        """The entity's name, type, the aliases the user set, and the other wordings found automatically."""
        db = self._require_db()
        row = self._live_entity(db, artifact_id)
        meta = row.get("metadata") or {}
        rule = self._rule_for(row)
        mine = user_names.aliases_of(rule) if rule else []
        found = [a for a in meta.get("aliases") or [] if a not in mine]
        return {"artifact_id": row["artifact_id"], "name": row.get("exact_text") or "",
                "entity_type": meta.get("entity_type") or "", "type_label": type_label(meta.get("entity_type")),
                "aliases": mine, "found_aliases": found[:MAX_ALIASES_SHOWN * 5]}

    def set_entity_aliases(self, artifact_id: str, aliases: List[str]) -> Dict[str, Any]:
        """Wordings that mean this entity ("sickness" for "disease"): every occurrence becomes its mention.

        Recorded on the user's declaration of the entity's name (created if needed, keeping
        the entity's type and key), so it survives re-extraction; the sources containing the
        name or any old or new alias are re-run."""
        db = self._require_db()
        row = self._live_entity(db, artifact_id)
        meta = row.get("metadata") or {}
        previous, kind = self._rule_for(row), meta.get("entity_type") or ""
        name = user_names.clean_name(((previous or {}).get("metadata") or {}).get("surface") or row.get("exact_text") or "")
        problem = user_names.name_problem(name, kind)
        if problem:
            raise ValueError(f"Aliases cannot be set on this entity: {problem}")
        wanted = self._clean_aliases(name, kind, aliases)
        old = user_names.aliases_of(previous) if previous else []
        texts = [name, *wanted, *old]
        sources = sorted({s for text in texts for s in db.sources_containing_text(text)}
                         | set(((previous or {}).get("metadata") or {}).get("source_ids") or []))
        metadata = {**((previous or {}).get("metadata") or {}), "surface": name, "aliases": wanted,
                    "target_key": row.get("normalized_key") or normalize_key(name, kind), "source_ids": sources}
        metadata.setdefault("created_by", "user")
        metadata.setdefault("declared_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
        with db._write_lock, self.project_manager.db_lock:
            for stale in self._all_declared(name):
                if stale.get("entity_type") != kind:
                    db.forget_user_entity(stale["rule_id"])
            rule_id = db.declare_user_entity(kind, user_names.folded(name), metadata)
        queued = self._rerun(sources, force=bool(set(old) - set(wanted)))
        return {"rule_id": rule_id, "artifact_id": row["artifact_id"], "name": name, "aliases": wanted,
                "sources": len(sources), "queued": queued}

    def add_entity_alias(self, artifact_id: str, alias: str) -> Dict[str, Any]:
        """Add one alias (a selected wording) to the entity's aliases."""
        current = self.entity_aliases(artifact_id)
        return self.set_entity_aliases(current["artifact_id"], [*current["aliases"], alias])

    def _rule_for(self, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The user's declaration behind this entity: by the key its aliases join, else by name."""
        kind, key = (row.get("metadata") or {}).get("entity_type") or "", row.get("normalized_key") or ""
        rules = [r for r in self.db.user_entity_names() if r.get("entity_type") == kind]
        for rule in rules:
            meta = rule.get("metadata") or {}
            if key and (meta.get("target_key") or normalize_key(meta.get("surface") or "", kind)) == key:
                return rule
        folded = user_names.folded(row.get("exact_text") or "")
        return next((rule for rule in rules if rule.get("key") == folded), None)

    @staticmethod
    def _clean_aliases(name: str, kind: str, aliases: List[str]) -> List[str]:
        cleaned = []
        for alias in aliases or []:
            alias = user_names.clean_name(alias)
            if not alias or user_names.folded(alias) == user_names.folded(name):
                continue
            problem = user_names.name_problem(alias, kind)
            if problem:
                raise ValueError(f"“{alias}”: {problem}")
            if user_names.folded(alias) not in {user_names.folded(a) for a in cleaned}:
                cleaned.append(alias)
        if len(cleaned) > user_names.MAX_ALIASES:
            raise ValueError(f"An entity can have at most {user_names.MAX_ALIASES} aliases.")
        return cleaned

    def _live_entity(self, db, artifact_id: str) -> Dict[str, Any]:
        current = db.resolve_current_artifact_id(artifact_id) or artifact_id
        row = db.get_artifact(current)
        if not row or row.get("artifact_type") != "entity" or row.get("review_state") in _RETIRED_STATES:
            raise ValueError("That entity no longer exists; refresh and choose it again.")
        return row

    # --------------------------------------------------------------- helpers

    def _rerun(self, source_ids: List[str], *, force: bool) -> int:
        if not self.scheduler:
            return 0
        queued = 0
        for source_id in source_ids:
            jobs = self.scheduler.enqueue_source(source_id, stages=list(RERUN_STAGES),
                                                 force_stages=list(RERUN_STAGES) if force else None)
            queued += 1 if jobs else 0
        return queued

    def _declared(self, name: str) -> Optional[Dict[str, Any]]:
        rows = self._all_declared(name)
        return rows[-1] if rows else None

    def _all_declared(self, name: str) -> List[Dict[str, Any]]:
        key = user_names.folded(name)
        return [row for row in self.db.user_entity_names() if row.get("key") == key]

    def _source_id(self, path: str) -> str:
        if not path or self.project_manager is None:
            return ""
        record = self.project_manager.get_source_record_by_path(path)
        return str((record or {}).get("id") or "")

    def _require_db(self):
        db = self.db
        if db is None:
            raise ValueError("Open a project first.")
        return db
