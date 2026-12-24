"""Saved reading lists in project metadata (``reading_lists_v1``).

A saved list keeps the request, the result snapshot, the project revision token
and the embedding model it was built with. Reopening shows the snapshot as it
was, with a "project changed since saved" note when the token differs, so the
user can run it again. Writes are guarded by a token of the stored text, so two
windows saving at once never overwrite each other silently.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List

METADATA_KEY = "reading_lists_v1"
SCHEMA_VERSION = 1
MAX_LISTS = 30
MAX_LIST_BYTES = 512 * 1024
MAX_STORE_BYTES = 8 * 1024 * 1024
MAX_NAME = 80
_EMPTY = json.dumps({"schema_version": SCHEMA_VERSION, "lists": []})


def _raw(project_manager) -> str:
    raw = project_manager.get_metadata(METADATA_KEY, _EMPTY) or _EMPTY
    return raw if isinstance(raw, str) else json.dumps(raw)


def read(project_manager) -> Dict[str, Any]:
    raw = _raw(project_manager)
    try:
        store = json.loads(raw)
        if store.get("schema_version") != SCHEMA_VERSION or not isinstance(store.get("lists"), list):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Saved reading lists could not be read; nothing was changed.") from None
    return {"lists": store["lists"], "token": hashlib.sha256(raw.encode()).hexdigest()}


def summaries(project_manager) -> Dict[str, Any]:
    store = read(project_manager)
    rows = [{key: item.get(key) for key in ("id", "name", "saved_at", "revision_token", "model")}
            | {"terms": [t.get("text") for t in (item.get("request") or {}).get("terms") or []]}
            for item in store["lists"]]
    return {"lists": rows, "token": store["token"]}


def get(project_manager, list_id: str) -> Dict[str, Any]:
    for item in read(project_manager)["lists"]:
        if item.get("id") == list_id:
            return item
    raise ValueError("That saved reading list no longer exists.")


def save(project_manager, *, name: str, request: Dict[str, Any], result: Dict[str, Any],
         expected_token: str = "", list_id: str = "") -> Dict[str, Any]:
    name = " ".join(str(name or "").split())
    if not 1 <= len(name) <= MAX_NAME:
        raise ValueError(f"Give the list a name of 1 to {MAX_NAME} characters.")
    store = read(project_manager)
    if expected_token and expected_token != store["token"]:
        raise ValueError("Saved lists changed in another window; reopen the list and save again.")
    lists: List[Dict[str, Any]] = [item for item in store["lists"] if item.get("id") != list_id]
    if len(lists) >= MAX_LISTS:
        raise ValueError(f"At most {MAX_LISTS} reading lists can be saved; delete one first.")
    item = {"id": list_id or str(uuid.uuid4()), "name": name, "request": request, "result": result,
            "revision_token": result.get("revision_token") or "", "model": result.get("model") or "",
            "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if len(json.dumps(item).encode()) > MAX_LIST_BYTES:
        item["result"] = {**result, "matches": [], "trimmed": True}       # keep ranges and sources
    lists.append(item)
    _write(project_manager, lists)
    return {"id": item["id"], "name": name}


def delete(project_manager, list_id: str, expected_token: str = "") -> Dict[str, Any]:
    store = read(project_manager)
    if expected_token and expected_token != store["token"]:
        raise ValueError("Saved lists changed in another window; reopen them and try again.")
    lists = [item for item in store["lists"] if item.get("id") != list_id]
    _write(project_manager, lists)
    return {"id": list_id, "removed": len(lists) != len(store["lists"])}


def _write(project_manager, lists) -> None:
    text = json.dumps({"schema_version": SCHEMA_VERSION, "lists": lists})
    if len(text.encode()) > MAX_STORE_BYTES:
        raise ValueError("Saved reading lists are too large; delete an older list first.")
    project_manager.set_metadata(METADATA_KEY, text)
