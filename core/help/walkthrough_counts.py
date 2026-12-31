"""
core/help/walkthrough_counts.py

Things a walkthrough step can wait to see one more of: ``done_when: {more: project.claims}``.
The step is done when the number has grown since the step came on screen, however the user did it,
so a project that already holds claims does not finish the step by itself.

``done_when: {changed: note.texts}`` waits for a text that was there when the step came on screen to be
different. A new one does not count, so "improve a note" is not finished by writing another.

A count is read from what is stored, about once a second while its step is shown. It never waits
for the project's lock: while another part of Papyrus is writing, the next look does it.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Callable, NamedTuple, Optional

from core.help.ui_target_registry import UITargetRegistry
from core.ontology.source_identity import path_aliases, source_key
from core.help.walkthrough_texts import TEXTS, install_texts     # noqa: F401  (TEXTS: for the validation)

_CARDS = "SELECT COUNT(*) FROM view_entity_meta m JOIN entities e ON e.id = m.entity_id"
_REPLIES = "SELECT COUNT(*) FROM chat_messages WHERE role = 'ai' AND tab_name = "
PROJECT_COUNTS = {
    "project.sources": "SELECT COUNT(*) FROM sources",
    "project.highlights": "SELECT COUNT(*) FROM highlights",
    "project.notes": "SELECT COUNT(*) FROM highlights WHERE TRIM(COALESCE(note_content, '')) <> ''",
    "project.cards": _CARDS,
    "project.claims": f"{_CARDS} WHERE e.entity_type = 'entity.claim'",
    "project.links": "SELECT COUNT(*) FROM relations",
    "project.evidence_links": "SELECT COUNT(*) FROM relations "
                              "WHERE relation_type IN ('relation.supports', 'relation.contradicts')",
    "project.tagged": "SELECT COUNT(*) FROM doc_tags",
    "project.todos": "SELECT COUNT(*) FROM todo_items",
    "project.todos_done": "SELECT COUNT(*) FROM todo_items WHERE status = 'done'",
    "project.essay_text": "SELECT COALESCE(SUM(LENGTH(content)), 0) FROM essays",      # more text was saved
    "project.chat_replies": f"{_REPLIES}'chat_dock'",
    "project.brainstorm_replies": f"{_REPLIES}'brainstorm_dock'",
}
PROFILES = "library.profiles"
JUMPS = "reader.jumps"              # "Jump to source" and clicked citations; registered by gui/help/feature_targets.py
NOTES_OPENED = "reader.notes_opened"    # note boxes opened on a highlight; also from feature_targets.py
EVIDENCE_SOURCES = "project.evidence_sources"      # different documents that support or contradict something
COUNTS = (*PROJECT_COUNTS, EVIDENCE_SOURCES, PROFILES, JUMPS, NOTES_OPENED)
_EVIDENCE_CARDS = ("SELECT DISTINCT e.id, e.properties FROM relations r JOIN entities e ON e.id = r.source_id "
                   "WHERE r.relation_type IN ('relation.supports', 'relation.contradicts')")


class Count(NamedTuple):
    scope: str                      # numbers of two projects are never compared
    number: int


def install_counts(targets: UITargetRegistry, project_manager, methodology_service: Callable[[], Any]) -> None:
    for name, sql in PROJECT_COUNTS.items():
        targets.register_count(name, lambda sql=sql: project_count(project_manager, sql))
    targets.register_count(EVIDENCE_SOURCES, lambda: _evidence_sources(project_manager))
    install_texts(targets, project_manager)
    targets.register_count(PROFILES, lambda: _profiles(methodology_service()))


def project_count(project_manager, sql: str) -> Optional[Count]:
    """None when no project is open or it is being written to at this moment."""
    rows = project_rows(project_manager, sql)
    return None if rows is None else Count(project_manager.project_filepath, rows[0][0])


def project_rows(project_manager, sql: str) -> Optional[list]:
    lock = project_manager.db_lock
    if not lock.acquire(blocking=False):
        return None
    try:
        connection = project_manager._conn
        if connection is None or not project_manager.project_filepath:
            return None
        return connection.execute(sql).fetchall()
    finally:
        lock.release()


def _evidence_sources(project_manager) -> Optional[Count]:
    """Counted as the board counts them (core/ontology/source_identity.py): ten quotes of one paper are one."""
    rows = project_rows(project_manager, _EVIDENCE_CARDS)
    if rows is None:
        return None
    cards = [SimpleNamespace(properties=json.loads(properties or "{}")) for _identity, properties in rows]
    aliases = path_aliases(cards)
    return Count(project_manager.project_filepath, len({source_key(card, aliases) for card in cards} - {None}))


def _profiles(service: Any) -> Optional[Count]:
    if service is None:
        return None
    return Count(PROFILES, service.library.db.row("SELECT COUNT(*) AS n FROM profiles")["n"])
