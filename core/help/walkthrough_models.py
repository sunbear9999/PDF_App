"""
core/help/walkthrough_models.py

What a guided walkthrough is made of. Pure dataclasses; the YAML fields have the same names
(see walkthrough_loader.py), and content/walkthroughs/ holds the files.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.help.guidance import ADVANCE_NEXT

READY = "ready"
DRAFT = "draft"                     # never shown to users, see walkthrough_registry.published
NO_CONTEXT, ANY_PROJECT, EXAMPLE_PROJECT = "none", "any_project", "example_project"
CONTEXTS = (NO_CONTEXT, ANY_PROJECT, EXAMPLE_PROJECT)
ROUTE_KINDS = ("event", "condition", "more", "changed", "click", "type")


@dataclass
class WalkthroughChecklistItem:
    id: str
    label: str


@dataclass
class WalkthroughFollowUp:
    """A later highlight in the same "Show me" guide ("now click JSTOR")."""
    target_id: str
    text: str
    advance: str = ADVANCE_NEXT


@dataclass
class WalkthroughHook:
    id: str
    label: str
    target_id: str
    spotlight_text: str = ""
    before_actions: list[dict[str, Any]] = field(default_factory=list)
    ai_only: bool = False
    # How the hook's own highlight continues: next_button, click or type (see core/help/guidance.py).
    advance: str = ADVANCE_NEXT
    then: list[WalkthroughFollowUp] = field(default_factory=list)


@dataclass(frozen=True)
class DoneRoute:
    """One way to finish a step: an event, a condition, one more of something, a changed text, or a click or typing."""
    kind: str
    name: str


@dataclass(frozen=True)
class DoneWhen:
    """Any one route finishes the step, or with ``every`` all of them do, in any order."""
    routes: tuple[DoneRoute, ...] = ()
    every: bool = False


@dataclass(frozen=True)
class WithoutCapability:
    """What a step offers when something it needs is not installed."""
    capability: str
    text: str = ""
    go_to: str = ""                 # id of the step that teaches the other way
    label: str = ""


@dataclass
class WalkthroughStep:
    id: str
    short_title: str
    title: str
    body: str
    habit: str = ""
    tip: str = ""
    contradiction_tip: str = ""
    loop_note: str = ""
    ai_off_note: str = ""
    show_where_label: str = ""
    target_id: str = ""
    before_actions: list[dict[str, Any]] = field(default_factory=list)
    hooks: list[WalkthroughHook] = field(default_factory=list)
    checklist: list[WalkthroughChecklistItem] = field(default_factory=list)
    done_when: DoneWhen = field(default_factory=DoneWhen)
    without: WithoutCapability | None = None
    next: str = ""                  # id of the step that follows, when it is not the next one
    help: str = ""                  # help topic id
    object: str = ""                # a name from assets/example_project/objects.json, to show on request
    needs: list[str] | None = None  # capability ids; [] says "no models needed", None says nothing
    internet: bool = False
    hints: list[str] = field(default_factory=list)          # opened one at a time
    skippable: bool = True
    status: str = READY

    @property
    def required(self) -> list[str]:
        """Every capability the step cannot do without: ``needs``, and one whose absence sends the reader elsewhere."""
        implied = [self.without.capability] if self.without is not None and self.without.go_to else []
        return list(dict.fromkeys([*(self.needs or []), *implied]))


@dataclass
class WalkthroughSpec:
    id: str
    title: str
    subtitle: str = ""
    version: str = "1.0"
    disclaimer_title: str = "Before you start"
    disclaimer: str = ""
    example_topic_label: str = "Need an example topic?"
    example_topic: str = ""
    labels: dict[str, str] = field(default_factory=dict)
    steps: list[WalkthroughStep] = field(default_factory=list)
    source_path: str = ""
    errors: list[str] = field(default_factory=list)
    category: str = "Getting started"
    order: int = 50                 # within its category
    minutes: int = 0                # 0: takes as long as it takes
    level: str = "beginner"         # beginner | intermediate | advanced
    context: str = NO_CONTEXT
    requires: list[str] = field(default_factory=list)       # capability ids it cannot be done without
    prerequisites: list[str] = field(default_factory=list)  # walkthroughs that help to do first
    outcome: str = ""               # what the user has at the end
    help: list[str] = field(default_factory=list)           # related help topics
    status: str = READY
    release: str = ""               # core/registries/release_availability.py feature
    plugin_id: str = ""

    def label(self, key: str, default: str = "") -> str:
        return self.labels.get(key) or default

    def index_of(self, step_id: str) -> int:
        return next((i for i, step in enumerate(self.steps) if step.id == step_id), -1)


@dataclass
class WalkthroughProgress:
    """Kept by step id, so editing or reordering a walkthrough does not lose anybody's place."""
    step_id: str = ""
    done: set[str] = field(default_factory=set)
    checked: set[str] = field(default_factory=set)          # "<step id>.<checklist id>"
    completed: bool = False
    version: str = ""

    @property
    def started(self) -> bool:
        return bool(self.step_id or self.done or self.checked or self.completed)
