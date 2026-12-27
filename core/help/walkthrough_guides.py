"""The highlights a walkthrough step offers, as steps for the tutorial engine.

Used by the walkthrough dock and by to-do plans, so both show the same thing."""
from __future__ import annotations

from typing import List

from core.help.guidance import ADVANCE_CLICK, ADVANCE_NEXT, ADVANCE_TYPE
from core.help.models import TutorialStep
from core.help.walkthrough_models import WalkthroughHook, WalkthroughStep

GUIDE_PREFIX = "_guide.walkthrough."
_SHORT_TEXT = 220


def hook_guide(step: WalkthroughStep, hook: WalkthroughHook) -> List[TutorialStep]:
    base = f"walkthrough.{step.id}.{hook.id}"
    first = TutorialStep(id=base, target_id=hook.target_id, text=hook.spotlight_text or f"**{step.title}**\n\n{hook.label}",
                         before_actions=list(hook.before_actions), advance_condition=hook.advance)
    return [first] + [TutorialStep(id=f"{base}.then{n}", target_id=f.target_id, text=f.text, advance_condition=f.advance)
                      for n, f in enumerate(hook.then)]


def step_guide(step: WalkthroughStep) -> List[TutorialStep]:
    """The step's own control. It closes by itself when clicking or typing there finishes the step."""
    if not step.target_id:
        return []
    kinds = {route.kind for route in step.done_when.routes if route.name == step.target_id}
    advance = ADVANCE_CLICK if "click" in kinds else ADVANCE_TYPE if "type" in kinds else ADVANCE_NEXT
    return [TutorialStep(id=f"walkthrough.{step.id}", target_id=step.target_id, advance_condition=advance,
                         text=f"**{step.title}**\n\n{step.habit or _short(step.body)}",
                         before_actions=list(step.before_actions))]


def _short(text: str) -> str:
    if len(text) <= _SHORT_TEXT:
        return text
    return text[:_SHORT_TEXT].rsplit(" ", 1)[0].rstrip() + "…"
