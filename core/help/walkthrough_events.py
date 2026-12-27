"""
core/help/walkthrough_events.py

The events a walkthrough step may wait for: ``done_when: {event: source.registered}``.
Each is an EventBus signal and, where one signal carries several events, the event's name.
What appears in the project (a highlight, a card, a link) is better waited for with ``more``, see
walkthrough_counts.py: not every way of making one is announced.
A definition can only use the names below, never a signal of its own choosing. Plugins add
conditions instead (``api.register_walkthrough_condition``).
"""
from __future__ import annotations

from typing import Any, NamedTuple


class BusEvent(NamedTuple):
    signal: str
    event: str = ""                 # "" when the signal means one thing only


EVENTS: dict[str, BusEvent] = {
    "project.opened": BusEvent("project_loaded"),
    "source.registered": BusEvent("source_added"),
    "source.opened": BusEvent("source_opened"),
    "finding.reviewed": BusEvent("intelligence_state_changed", "ARTIFACT_REVIEWED"),
    "knowledge.reviewed": BusEvent("intelligence_state_changed", "KNOWLEDGE_REVIEWED"),
    "todo.changed": BusEvent("todo_changed"),
}


def matches(wanted: BusEvent, args: tuple[Any, ...]) -> bool:
    return not wanted.event or bool(args) and getattr(args[0], "name", "") == wanted.event
