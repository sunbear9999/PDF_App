"""Texts of the project a walkthrough step can wait to see changed: ``done_when: {changed: note.texts}``."""
from __future__ import annotations

import json
from typing import Any, NamedTuple, Optional

TEXTS = ("note.texts", "scratchpad.text")


class Texts(NamedTuple):
    scope: str                      # texts of two projects are never compared
    found: dict[str, int]           # id → fingerprint of the text; empty texts are left out


def install_texts(targets, project_manager) -> None:
    targets.register_count("note.texts", lambda: _notes(project_manager))
    targets.register_count("scratchpad.text", lambda: _pads(project_manager))


def changed(start: Any, now: Any) -> bool:
    """A text of ``start`` is different now. Deleting one, or emptying it, is not improving it."""
    return any(key in now.found and now.found[key] != value for key, value in start.found.items())


def _notes(project_manager) -> Optional[Texts]:
    return _texts(project_manager, "SELECT id, note_content FROM highlights WHERE TRIM(COALESCE(note_content, '')) <> ''")


def _pads(project_manager) -> Optional[Texts]:
    from core.help.walkthrough_counts import project_rows
    from core.services.scratchpad_service import METADATA_KEY
    rows = project_rows(project_manager, f"SELECT value FROM metadata WHERE key = '{METADATA_KEY}'")
    if rows is None:
        return None
    try:
        pads = json.loads(rows[0][0])["pads"] if rows else []
    except (ValueError, KeyError, TypeError):
        pads = []
    # An empty pad is kept here: writing the first words in it is what the step asks for.
    return Texts(project_manager.project_filepath, {str(pad.get("id")): hash((pad.get("text") or "").strip()) for pad in pads})


def _texts(project_manager, sql: str) -> Optional[Texts]:
    from core.help.walkthrough_counts import project_rows
    rows = project_rows(project_manager, sql)
    return None if rows is None else Texts(project_manager.project_filepath, {key: hash(text.strip()) for key, text in rows})
