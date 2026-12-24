"""To-do events: lists, groups or items changed, and items completed.

Emitted by ``TodoService`` after its transaction commits, on ``EventBus.todo_changed``.
Payloads carry ids only; listeners re-read what they show.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

from .base import BasePayload


class TodoEvent(Enum):
    CHANGED = auto()       # anything in the lists named changed
    COMPLETED = auto()     # these items were marked done (plugins may react)
    SUGGESTED = auto()     # these items now carry a "looks done" suggestion


@dataclass
class TodoPayload(BasePayload):
    list_ids: tuple = ()
    item_ids: tuple = ()
    reason: str = ""                 # "add", "status", "move", "undo", …
    undo_token: str = ""
    parent_offers: tuple = ()        # parents whose children are now all done (offer to complete)


__all__ = ["TodoEvent", "TodoPayload"]
