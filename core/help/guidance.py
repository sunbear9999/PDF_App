"""
core/help/guidance.py

Tutorials teach; they do not act for the user. A step's ``open_dock`` and
``select_tab`` actions become guided steps placed before it: the overlay
highlights the control that does it ("Click 🔬 Research Assistant") and the
tutorial continues by itself once the user has done it. Actions with no
registered guide keep their old behaviour, so no tutorial breaks.

Pure Python (no widgets): the GUI supplies guides through
``UITargetRegistry.set_guide_provider``.
"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, List

from core.help.models import TutorialStep

if TYPE_CHECKING:
    from core.help.ui_target_registry import UITargetRegistry

GUIDED_ACTIONS = ("open_dock", "select_tab")
UNTIL = "until:"
# Advance conditions a step may use. ``until:<condition>`` waits for a registered
# condition (and is skipped when it already holds on arrival).
ADVANCE_NEXT = "next_button"
ADVANCE_CLICK = "click"
ADVANCE_TYPE = "type"
ADVANCE_ALIASES = {"widget_clicked": ADVANCE_CLICK, "text_entered": ADVANCE_TYPE}
ADVANCE_MODES = (ADVANCE_NEXT, ADVANCE_CLICK, ADVANCE_TYPE)


def normalized_advance(value: str) -> str:
    value = str(value or ADVANCE_NEXT).strip()
    return ADVANCE_ALIASES.get(value, value)


def is_valid_advance(value: str) -> bool:
    value = normalized_advance(value)
    return value in ADVANCE_MODES or (value.startswith(UNTIL) and len(value) > len(UNTIL))


def until_condition(step: TutorialStep) -> str:
    value = normalized_advance(step.advance_condition)
    return value[len(UNTIL):] if value.startswith(UNTIL) else ""


def expand_steps(steps: List[TutorialStep], targets: "UITargetRegistry") -> List[TutorialStep]:
    """Insert a guided step before each step for every dock/tab it needs opened."""
    expanded: List[TutorialStep] = []
    for step in steps:
        remaining = []
        for number, action in enumerate(step.before_actions or []):
            guide = targets.guide_for(action) if action.get("type") in GUIDED_ACTIONS else None
            if guide is None:
                remaining.append(action)
                continue
            advance = UNTIL + guide["done"]
            if expanded and expanded[-1].advance_condition == advance:
                continue                       # the same dock/tab asked for twice in a row
            expanded.append(TutorialStep(
                id=f"{step.id}.guide{number}", target_id=guide["target_id"], text=guide["text"],
                advance_condition=advance, optional=True))
        expanded.append(replace(step, before_actions=remaining))
    return expanded
