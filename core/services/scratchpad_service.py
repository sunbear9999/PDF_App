"""Saved scratchpads: free text that stays with the project.

Every scratchpad is saved in project metadata (``scratchpads_v1``) as
``{id, title, text, app_key, dock, revision, updated_at}``. ``dock`` is the dock's
object name, so a layout restored on the next start reopens the same pad.

Apps add to a pad with ``append_unique``: one app-managed pad per ``app_key`` (the
Reading list uses ``"to_find"``, titled "To find"), created blank on first use.
Lines are only ever appended, never rewritten, and a line whose key (a DOI or a
normalised title) already appears in the pad is skipped, so the user's own edits
and ticks are kept. An editor that saves text based on an older revision gets
those appended lines merged back in, so an autosave racing an append never loses
it.

Methods touch the project database: call them off the Qt thread
(``ArtifactTaskRunner(service_name="scratchpad_service")``), except ``flush``-style
saves at project backup, which are a single small statement.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from core.events.domains.gui_events import GuiEvent, ScratchpadPayload

METADATA_KEY = "scratchpads_v1"
SCHEMA_VERSION = 1
MAX_PADS = 200
MAX_PAD_CHARS = 1_000_000
MAX_STORE_BYTES = 16 * 1024 * 1024
MAX_TITLE = 80
APPEND_LOG = 50                    # app appends remembered per pad, for merging stale saves
TO_FIND_KEY, TO_FIND_TITLE = "to_find", "To find"


def normalise_key(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s./:-]", " ", str(text or "").casefold()).split())


class ScratchpadService:
    manages_project_locks = True

    def __init__(self, project_manager: Any = None, bus: Any = None) -> None:
        self.project_manager, self.bus = project_manager, bus

    @property
    def db(self):
        return getattr(self.project_manager, "db_intelligence", None)

    # ---------------------------------------------------------------- reads
    def list_pads(self) -> List[Dict[str, Any]]:
        return [{key: pad.get(key) for key in ("id", "title", "app_key", "dock", "revision", "updated_at")}
                | {"chars": len(pad.get("text") or "")} for pad in self._read()]

    def get_pad(self, pad_id: str) -> Optional[Dict[str, Any]]:
        return next((self._public(p) for p in self._read() if p["id"] == pad_id), None)

    def pad_for_dock(self, dock: str) -> Optional[Dict[str, Any]]:
        return next((self._public(p) for p in self._read() if dock and p.get("dock") == dock), None)

    # --------------------------------------------------------------- writes
    def save_pad(self, pad_id: str, text: str, *, title: str = "", base_revision: int = 0,
                 dock: str = "") -> Dict[str, Any]:
        """Save an editor's text. Lines an app appended after ``base_revision`` are kept."""
        text = str(text or "")[:MAX_PAD_CHARS]
        with self.project_manager.db_lock:
            pads = self._read()
            pad = next((p for p in pads if p["id"] == pad_id), None)
            if pad is None:
                pad = self._new(pad_id, title or "Scratchpad")
                pads.append(pad)
            merged = False
            for revision, lines in pad.get("appends") or []:
                if revision > int(base_revision or 0):
                    missing = [line for line in lines if line not in text]
                    if missing:
                        text = text.rstrip("\n") + ("\n" if text.strip() else "") + "\n".join(missing) + "\n"
                        merged = True
            if dock:
                for other in pads:
                    if other is not pad and other.get("dock") == dock:
                        other["dock"] = ""                   # one pad per dock
                pad["dock"] = dock
            pad.update(text=text, title=_title(title) or pad["title"], revision=pad["revision"] + 1, updated_at=_now())
            self._write(pads)
        return {"id": pad["id"], "revision": pad["revision"], "text": text, "merged": merged, "title": pad["title"]}

    def rename_pad(self, pad_id: str, title: str) -> Dict[str, Any]:
        with self.project_manager.db_lock:
            pads = self._read()
            pad = self._find(pads, pad_id)
            pad.update(title=_title(title) or pad["title"], updated_at=_now())
            self._write(pads)
        return {"id": pad_id, "title": pad["title"]}

    def release_dock(self, pad_id: str) -> None:
        """The pad's dock was closed: the pad stays saved but no longer reopens with the layout."""
        with self.project_manager.db_lock:
            pads = self._read()
            for pad in pads:
                if pad["id"] == pad_id:
                    pad["dock"] = ""
            self._write(pads)

    def delete_pad(self, pad_id: str) -> Dict[str, Any]:
        with self.project_manager.db_lock:
            pads = self._read()
            kept = [p for p in pads if p["id"] != pad_id]
            self._write(kept)
        return {"id": pad_id, "removed": len(kept) != len(pads)}

    def append_unique(self, app_key: str, lines: List[str], keys: Optional[List[str]] = None,
                      title: str = "") -> Dict[str, Any]:
        """Append ``lines`` to the app's pad, skipping any whose key is already in it."""
        if not app_key:
            raise ValueError("An app pad needs a key.")
        keys = list(keys or lines)
        with self.project_manager.db_lock:
            pads = self._read()
            pad = next((p for p in pads if p.get("app_key") == app_key), None)
            if pad is None:
                pad = self._new(str(uuid.uuid4()), title or app_key.replace("_", " ").capitalize(), app_key)
                pads.append(pad)
            present = normalise_key(pad["text"])
            added, skipped = [], 0
            for line, key in zip(lines, keys):
                key = normalise_key(key)
                line = " ".join(str(line or "").split())
                if not line or (key and key in present) or line in added:
                    skipped += 1
                    continue
                added.append(line)
                present += " " + key
            if added:
                text = pad["text"].rstrip("\n")
                pad["text"] = (text + "\n" if text else "") + "\n".join(added) + "\n"
                pad["revision"] += 1
                pad["appends"] = (pad.get("appends") or [])[-(APPEND_LOG - 1):] + [[pad["revision"], added]]
                pad["updated_at"] = _now()
                self._write(pads)
        if added:
            self._emit(pad["id"], pad["revision"], added)
        return {"pad_id": pad["id"], "title": pad["title"], "added": len(added), "skipped": skipped,
                "revision": pad["revision"]}

    # ------------------------------------------------------------- plumbing
    def _read(self) -> List[Dict[str, Any]]:
        pm = self.project_manager
        if pm is None or getattr(getattr(pm, "db_intelligence", None), "_conn", None) is None:
            raise ValueError("Open a project first.")
        raw = pm.get_metadata(METADATA_KEY, "") or ""
        if not raw:
            return []
        try:
            store = json.loads(raw)
            if store.get("schema_version") != SCHEMA_VERSION or not isinstance(store.get("pads"), list):
                raise ValueError
            return [self._valid(pad) for pad in store["pads"]]
        except (ValueError, TypeError, AttributeError, KeyError):
            raise ValueError("Saved scratchpads could not be read; nothing was changed.") from None

    def _write(self, pads: List[Dict[str, Any]]) -> None:
        if len(pads) > MAX_PADS:
            raise ValueError(f"At most {MAX_PADS} scratchpads can be saved; delete one first.")
        text = json.dumps({"schema_version": SCHEMA_VERSION, "pads": pads})
        if len(text.encode()) > MAX_STORE_BYTES:
            raise ValueError("Scratchpads are too large to save; shorten or delete one.")
        self.project_manager.set_metadata(METADATA_KEY, text)

    @staticmethod
    def _valid(pad: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(pad.get("id"), str) or not isinstance(pad.get("text"), str):
            raise ValueError
        return {"id": pad["id"], "title": _title(pad.get("title")) or "Scratchpad", "text": pad["text"],
                "app_key": str(pad.get("app_key") or ""), "dock": str(pad.get("dock") or ""),
                "revision": int(pad.get("revision") or 0), "updated_at": str(pad.get("updated_at") or ""),
                "appends": [[int(r), [str(x) for x in lines]] for r, lines in pad.get("appends") or []]}

    @staticmethod
    def _new(pad_id: str, title: str, app_key: str = "") -> Dict[str, Any]:
        return {"id": pad_id, "title": _title(title) or "Scratchpad", "text": "", "app_key": app_key, "dock": "",
                "revision": 0, "updated_at": _now(), "appends": []}

    @staticmethod
    def _find(pads, pad_id):
        for pad in pads:
            if pad["id"] == pad_id:
                return pad
        raise ValueError("That scratchpad no longer exists.")

    @staticmethod
    def _public(pad: Dict[str, Any]) -> Dict[str, Any]:
        return {key: value for key, value in pad.items() if key != "appends"}

    def _emit(self, pad_id: str, revision: int, lines: List[str]) -> None:
        bus = self.bus or getattr(self.project_manager, "bus", None)
        signal = getattr(bus, "gui_action_requested", None)
        if signal is not None:
            signal.emit(GuiEvent.SCRATCHPAD_CHANGED, ScratchpadPayload(pad_id=pad_id, revision=revision,
                                                                       appended=tuple(lines)))


def _title(value: Any) -> str:
    return " ".join(str(value or "").split())[:MAX_TITLE]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
