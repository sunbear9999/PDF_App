"""
core/help/walkthrough_counts.py

Things a walkthrough step can wait to see one more of: ``done_when: {more: project.claims}``.
The step is done when the number has grown since the step came on screen, however the user did it,
so a project that already holds claims does not finish the step by itself.

A count is read from what is stored, about once a second while its step is shown. It never waits
for the project's lock: while another part of Papyrus is writing, the next look does it.
"""
from __future__ import annotations

from typing import Any, Callable, NamedTuple, Optional

from core.help.ui_target_registry import UITargetRegistry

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
    "project.essay_text": "SELECT COALESCE(SUM(LENGTH(content)), 0) FROM essays",      # more text was saved
    "project.chat_replies": f"{_REPLIES}'chat_dock'",
    "project.brainstorm_replies": f"{_REPLIES}'brainstorm_dock'",
}
PROFILES = "library.profiles"
JUMPS = "reader.jumps"              # "Jump to source" and clicked citations; registered by gui/help/feature_targets.py
COUNTS = (*PROJECT_COUNTS, PROFILES, JUMPS)


class Count(NamedTuple):
    scope: str                      # numbers of two projects are never compared
    number: int


def install_counts(targets: UITargetRegistry, project_manager, methodology_service: Callable[[], Any]) -> None:
    for name, sql in PROJECT_COUNTS.items():
        targets.register_count(name, lambda sql=sql: project_count(project_manager, sql))
    targets.register_count(PROFILES, lambda: _profiles(methodology_service()))


def project_count(project_manager, sql: str) -> Optional[Count]:
    """None when no project is open or it is being written to at this moment."""
    lock = project_manager.db_lock
    if not lock.acquire(blocking=False):
        return None
    try:
        connection = project_manager._conn
        if connection is None or not project_manager.project_filepath:
            return None
        return Count(project_manager.project_filepath, connection.execute(sql).fetchone()[0])
    finally:
        lock.release()


def _profiles(service: Any) -> Optional[Count]:
    if service is None:
        return None
    return Count(PROFILES, service.library.db.row("SELECT COUNT(*) AS n FROM profiles")["n"])
