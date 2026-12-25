"""Methodology profiles: which library documents ground an answer, and in what order.

App-wide and independent of projects. A profile only refers to documents, so the same
document can serve many profiles, and removing it from one changes nothing else.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from core.services.methodology.library import READY, MethodologyLibrary, now

DEFAULT_PROFILE_ID = "profile.general-academic-research"
DEFAULT_NAME = "General Academic Research"
DEFAULT_SETTING = "default_profile"
PROFILE_SCHEMA_VERSION = 1
MIN_PRIORITY, MAX_PRIORITY = -2, 2
FIELDS = ("name", "description", "discipline", "guidance")
LIMITS = {"name": 120, "description": 2000, "discipline": 120, "guidance": 4000}


class MethodologyProfiles:
    def __init__(self, library: MethodologyLibrary) -> None:
        self.library, self.db = library, library.db
        self.ensure_default()

    def ensure_default(self) -> None:
        if self.db.row("SELECT 1 AS x FROM profiles WHERE id=?", (DEFAULT_PROFILE_ID,)) is None:
            self._insert(DEFAULT_PROFILE_ID, {
                "name": DEFAULT_NAME, "discipline": "",
                "description": "General research methods: questions, sources, literature reviews, qualitative design "
                               "and analysis, argument, ethics. Uses the books included with Papyrus.",
                "guidance": ""}, protected=True)

    # ------------------------------------------------------------- reads
    def list(self) -> List[Dict[str, Any]]:
        rows = self.db.rows("SELECT * FROM profiles ORDER BY protected DESC, name COLLATE NOCASE")
        links = self.db.rows("SELECT * FROM profile_sources ORDER BY priority DESC, position")
        sources = {s["id"]: s for s in self.library.sources()}
        default = self.default_id()
        for row in rows:
            row["protected"], row["is_default"] = bool(row["protected"]), row["id"] == default
            row["sources"] = [{**link, "enabled": bool(link["enabled"]), "title": sources[link["source_id"]]["title"],
                               "status": sources[link["source_id"]]["status"]}
                              for link in links if link["profile_id"] == row["id"] and link["source_id"] in sources]
            row["usable"] = any(s["enabled"] and s["status"] == READY for s in row["sources"])
        return rows

    def get(self, profile_id: str) -> Optional[Dict[str, Any]]:
        return next((p for p in self.list() if p["id"] == profile_id), None)

    def default_id(self) -> str:
        chosen = self.db.setting(DEFAULT_SETTING, DEFAULT_PROFILE_ID)
        exists = self.db.row("SELECT 1 AS x FROM profiles WHERE id=?", (chosen,))
        return chosen if exists else DEFAULT_PROFILE_ID

    def resolve(self, *candidates: str) -> Dict[str, Any]:
        """The first candidate that still exists, else the app default. ``fell_back`` names a lost choice."""
        lost = ""
        for candidate in candidates:
            if not candidate:
                continue
            found = self.get(candidate)
            if found:
                return {**found, "fell_back": lost}
            lost = lost or candidate
        return {**self.get(self.default_id()), "fell_back": lost}

    # ------------------------------------------------------------ writes
    def create(self, name: str, *, source_ids: Optional[List[str]] = None, **fields: str) -> Dict[str, Any]:
        profile_id = f"profile.{uuid.uuid4().hex}"
        with self.db.transaction():
            self._insert(profile_id, {**fields, "name": self.free_name(name)})
            for source_id in source_ids or []:
                self.add_source(profile_id, source_id)
        return self.get(profile_id)

    def _insert(self, profile_id: str, fields: Dict[str, Any], protected: bool = False) -> None:
        self.db.upsert("profiles", {"id": profile_id, **_clean(fields), "protected": int(protected),
                                    "schema_version": PROFILE_SCHEMA_VERSION, "created_at": now(),
                                    "modified_at": now()})

    def update(self, profile_id: str, **fields: str) -> Dict[str, Any]:
        profile = self._require(profile_id)
        fields = _clean({key: value for key, value in fields.items() if key in FIELDS}, partial=True)
        if profile["protected"] and fields.get("name", profile["name"]) != profile["name"]:
            raise ValueError("The included profile keeps its name. Duplicate it to make your own version.")
        if "name" in fields and fields["name"].casefold() != profile["name"].casefold():
            fields["name"] = self.free_name(fields["name"])
        with self.db.transaction():
            for key, value in fields.items():
                self.db.run(f"UPDATE profiles SET {key}=? WHERE id=?", (value, profile_id))
            self._touch(profile_id)
        return self.get(profile_id)

    def duplicate(self, profile_id: str, name: str = "") -> Dict[str, Any]:
        original = self._require(profile_id)
        with self.db.transaction():
            copy = self.create(name or f"{original['name']} (copy)", **{k: original[k] for k in FIELDS if k != "name"})
            for link in original["sources"]:
                self._link(copy["id"], link["source_id"], link["enabled"], link["priority"], link["position"])
        return self.get(copy["id"])

    def delete(self, profile_id: str) -> None:
        if self._require(profile_id)["protected"]:
            raise ValueError("The included profile cannot be deleted.")
        with self.db.transaction():
            self.db.run("DELETE FROM profile_sources WHERE profile_id=?", (profile_id,))
            self.db.run("DELETE FROM profiles WHERE id=?", (profile_id,))

    def set_default(self, profile_id: str) -> None:
        self._require(profile_id)
        self.db.set_setting(DEFAULT_SETTING, profile_id)

    # ----------------------------------------------------------- sources
    def add_source(self, profile_id: str, source_id: str, *, enabled: bool = True, priority: int = 0) -> None:
        self._require(profile_id)
        source = self.library.source(source_id)
        if source is None or source["removed"]:
            raise ValueError("That document is no longer in the library.")
        if self.db.row("SELECT 1 AS x FROM profile_sources WHERE profile_id=? AND source_id=?", (profile_id, source_id)):
            return
        last = self.db.row("SELECT MAX(position) AS n FROM profile_sources WHERE profile_id=?", (profile_id,))["n"]
        self._link(profile_id, source_id, enabled, priority, (last if last is not None else -1) + 1)
        self._touch(profile_id)

    def remove_source(self, profile_id: str, source_id: str) -> None:
        """Take a document out of this profile only; it stays in the library and in other profiles."""
        self._require(profile_id)
        self.db.run("DELETE FROM profile_sources WHERE profile_id=? AND source_id=?", (profile_id, source_id))
        self._touch(profile_id)

    def set_source(self, profile_id: str, source_id: str, *, enabled: Optional[bool] = None,
                   priority: Optional[int] = None) -> None:
        self._require(profile_id)
        with self.db.transaction():
            for column, value in (("enabled", None if enabled is None else int(enabled)),
                                  ("priority", None if priority is None else _priority(priority))):
                if value is not None:
                    self.db.run(f"UPDATE profile_sources SET {column}=? WHERE profile_id=? AND source_id=?",
                                (value, profile_id, source_id))
            self._touch(profile_id)

    def _link(self, profile_id, source_id, enabled, priority, position) -> None:
        self.db.run("INSERT OR REPLACE INTO profile_sources VALUES(?,?,?,?,?)",
                    (profile_id, source_id, int(bool(enabled)), _priority(priority), int(position)))

    def _touch(self, profile_id: str) -> None:
        self.db.run("UPDATE profiles SET modified_at=? WHERE id=?", (now(), profile_id))

    def free_name(self, wanted: str) -> str:
        """``wanted``, or ``wanted (2)`` when another profile already has that name."""
        wanted = _clean({"name": wanted})["name"]
        taken = {row["name"].casefold() for row in self.db.rows("SELECT name FROM profiles")}
        name, number = wanted, 2
        while name.casefold() in taken:
            name, number = f"{wanted} ({number})", number + 1
        return name

    def _require(self, profile_id: str) -> Dict[str, Any]:
        found = self.get(profile_id)
        if found is None:
            raise ValueError("That profile no longer exists.")
        return found


def _priority(value: Any) -> int:
    return max(MIN_PRIORITY, min(MAX_PRIORITY, int(value)))


def _clean(fields: Dict[str, Any], partial: bool = False) -> Dict[str, str]:
    keys = [key for key in FIELDS if key in fields] if partial else list(FIELDS)
    cleaned = {key: str(fields.get(key) or "").strip()[:LIMITS[key]] for key in keys}
    if "name" in cleaned and not cleaned["name"]:
        raise ValueError("A profile needs a name.")
    return cleaned
