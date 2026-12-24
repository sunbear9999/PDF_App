"""
core/help/walkthrough_loader.py

Loads and validates the single human-editable YAML file for the Guided
Research Walkthrough (``core/help/content/research_walkthrough.yaml``).

Pure Python — no Qt imports — safe to import anywhere.
Malformed or missing files are logged and return a clear fallback spec so
Papyrus always starts cleanly.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

import yaml

from core.help.action_executor import ApprovedActionExecutor
from core.help.guidance import ADVANCE_NEXT, is_valid_advance, normalized_advance

log = logging.getLogger(__name__)

DEFAULT_WALKTHROUGH_PATH = os.path.join(
    os.path.dirname(__file__), "content", "research_walkthrough.yaml"
)

_REQUIRED_TOP_KEYS = ("id", "title", "disclaimer", "labels", "steps")
_REQUIRED_STEP_KEYS = ("id", "short_title", "title", "body")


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

    def label(self, key: str, default: str = "") -> str:
        return self.labels.get(key) or default


def validate_walkthrough_data(
    data: Any,
    known_targets: Optional[set[str]] = None,
) -> list[str]:
    """Return a list of schema error strings; empty list means valid."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["Top-level YAML document must be a mapping."]

    for key in _REQUIRED_TOP_KEYS:
        if key not in data or not data[key]:
            errors.append(f"Missing required top-level key: '{key}'.")

    if "labels" in data and not isinstance(data["labels"], dict):
        errors.append("'labels' must be a mapping of key -> string.")

    steps = data.get("steps")
    if not isinstance(steps, list) or not steps:
        errors.append("'steps' must be a non-empty list.")
        return errors

    seen_step_ids: set[str] = set()
    for idx, step in enumerate(steps):
        errors.extend(_validate_step(step, idx, seen_step_ids, known_targets))
    return errors


def _validate_step(
    step: Any,
    idx: int,
    seen_step_ids: set[str],
    known_targets: Optional[set[str]],
) -> list[str]:
    errors: list[str] = []
    if not isinstance(step, dict):
        return [f"Step #{idx} must be a mapping."]
    sid = str(step.get("id", "")).strip()
    for key in _REQUIRED_STEP_KEYS:
        if not isinstance(step.get(key), str) or not step[key].strip():
            errors.append(f"Step #{idx} ({sid or '?'}) missing non-empty string '{key}'.")
    if sid:
        if sid in seen_step_ids:
            errors.append(f"Duplicate step id: '{sid}'.")
        seen_step_ids.add(sid)

    checklist = step.get("checklist", [])
    if not isinstance(checklist, list):
        errors.append(f"Step '{sid or idx}' checklist must be a list.")
    else:
        seen_checks: set[str] = set()
        for c_idx, item in enumerate(checklist):
            if not isinstance(item, dict) or not item.get("id") or not item.get("label"):
                errors.append(f"Step '{sid or idx}' checklist item #{c_idx} needs 'id' and 'label'.")
                continue
            cid = str(item["id"])
            if cid in seen_checks:
                errors.append(f"Step '{sid or idx}' has duplicate checklist id '{cid}'.")
            seen_checks.add(cid)

    actions = step.get("before_actions", [])
    if not isinstance(actions, list):
        errors.append(f"Step '{sid or idx}' before_actions must be a list.")
    else:
        for a_idx, action in enumerate(actions):
            if not isinstance(action, dict):
                errors.append(f"Step '{sid or idx}' before_actions[{a_idx}] must be a mapping.")
                continue
            atype = action.get("type", "")
            if atype not in ApprovedActionExecutor.APPROVED_TYPES:
                errors.append(
                    f"Step '{sid or idx}' before_actions[{a_idx}] has unapproved type '{atype}'."
                )

    target_id = step.get("target_id", "")
    if target_id and known_targets is not None and target_id not in known_targets:
        errors.append(f"Step '{sid or idx}' references unknown target_id '{target_id}'.")

    hooks = step.get("hooks", [])
    if not isinstance(hooks, list):
        errors.append(f"Step '{sid or idx}' hooks must be a list.")
    else:
        seen_hooks: set[str] = set()
        for h_idx, hook in enumerate(hooks):
            errors.extend(_validate_hook(hook, sid or str(idx), h_idx, seen_hooks, known_targets))
    return errors


def _validate_hook(
    hook: Any,
    step_label: str,
    h_idx: int,
    seen_hooks: set[str],
    known_targets: Optional[set[str]],
) -> list[str]:
    errors: list[str] = []
    if not isinstance(hook, dict):
        return [f"Step '{step_label}' hooks[{h_idx}] must be a mapping."]
    hid = str(hook.get("id", "")).strip()
    if not hid or not hook.get("label") or not hook.get("target_id"):
        errors.append(
            f"Step '{step_label}' hooks[{h_idx}] needs 'id', 'label', and 'target_id'."
        )
        return errors
    if hid in seen_hooks:
        errors.append(f"Step '{step_label}' has duplicate hook id '{hid}'.")
    seen_hooks.add(hid)
    if known_targets is not None and hook["target_id"] not in known_targets:
        errors.append(
            f"Step '{step_label}' hook '{hid}' references unknown target_id '{hook['target_id']}'."
        )
    actions = hook.get("before_actions", [])
    if not isinstance(actions, list):
        errors.append(f"Step '{step_label}' hook '{hid}' before_actions must be a list.")
    else:
        for a_idx, action in enumerate(actions):
            if not isinstance(action, dict) or action.get("type", "") not in ApprovedActionExecutor.APPROVED_TYPES:
                errors.append(
                    f"Step '{step_label}' hook '{hid}' before_actions[{a_idx}] has unapproved type."
                )
    if not is_valid_advance(hook.get("advance", ADVANCE_NEXT)):
        errors.append(f"Step '{step_label}' hook '{hid}' has unknown advance '{hook.get('advance')}'.")
    follow_ups = hook.get("then", [])
    if not isinstance(follow_ups, list):
        errors.append(f"Step '{step_label}' hook '{hid}' then must be a list.")
        return errors
    for f_idx, item in enumerate(follow_ups):
        if not isinstance(item, dict) or not item.get("target_id") or not item.get("text"):
            errors.append(f"Step '{step_label}' hook '{hid}' then[{f_idx}] needs 'target_id' and 'text'.")
        elif not is_valid_advance(item.get("advance", ADVANCE_NEXT)):
            errors.append(f"Step '{step_label}' hook '{hid}' then[{f_idx}] has unknown advance.")
        elif known_targets is not None and item["target_id"] not in known_targets:
            errors.append(f"Step '{step_label}' hook '{hid}' then[{f_idx}] references unknown target_id.")
    return errors


def load_research_walkthrough(path: Optional[str] = None) -> WalkthroughSpec:
    """Load and parse the walkthrough YAML file. Never raises on content errors."""
    target_path = path or DEFAULT_WALKTHROUGH_PATH
    if not os.path.exists(target_path):
        msg = f"Walkthrough file not found: {target_path}"
        log.warning(msg)
        return _fallback_spec(target_path, [msg])

    try:
        with open(target_path, "r", encoding="utf-8") as handle:
            raw = yaml.safe_load(handle)
    except Exception as exc:
        msg = f"Failed to parse walkthrough YAML: {exc}"
        log.exception(msg)
        return _fallback_spec(target_path, [msg])

    errors = validate_walkthrough_data(raw)
    if errors:
        log.warning("Walkthrough YAML validation warnings (%s): %s", target_path, errors)
        if not isinstance(raw, dict) or not isinstance(raw.get("steps"), list):
            return _fallback_spec(target_path, errors)

    steps = [_parse_step(item) for item in raw.get("steps", []) if isinstance(item, dict)]
    labels_raw = raw.get("labels") if isinstance(raw.get("labels"), dict) else {}
    labels = {str(k): str(v) for k, v in labels_raw.items()}

    return WalkthroughSpec(
        id=str(raw.get("id", "core.walkthrough.research")),
        title=str(raw.get("title", "Guided Research Walkthrough")),
        subtitle=str(raw.get("subtitle", "")),
        version=str(raw.get("version", "1.0")),
        disclaimer_title=str(raw.get("disclaimer_title", "Before you start")),
        disclaimer=str(raw.get("disclaimer", "")),
        example_topic_label=str(raw.get("example_topic_label", "Need an example topic?")),
        example_topic=str(raw.get("example_topic", "")),
        labels=labels,
        steps=steps,
        source_path=target_path,
        errors=errors,
    )


def _parse_step(item: dict[str, Any]) -> WalkthroughStep:
    checks = [
        WalkthroughChecklistItem(id=str(c["id"]), label=str(c["label"]))
        for c in item.get("checklist", [])
        if isinstance(c, dict) and c.get("id") and c.get("label")
    ]
    actions = [
        dict(a)
        for a in item.get("before_actions", [])
        if isinstance(a, dict) and a.get("type") in ApprovedActionExecutor.APPROVED_TYPES
    ]
    hooks = [
        WalkthroughHook(
            id=str(h["id"]),
            label=str(h["label"]),
            target_id=str(h["target_id"]),
            spotlight_text=str(h.get("spotlight_text", "")),
            before_actions=[
                dict(a)
                for a in h.get("before_actions", [])
                if isinstance(a, dict) and a.get("type") in ApprovedActionExecutor.APPROVED_TYPES
            ],
            ai_only=bool(h.get("ai_only", False)),
            advance=normalized_advance(h.get("advance", ADVANCE_NEXT)),
            then=[
                WalkthroughFollowUp(str(f["target_id"]), str(f["text"]),
                                    normalized_advance(f.get("advance", ADVANCE_NEXT)))
                for f in h.get("then", []) or []
                if isinstance(f, dict) and f.get("target_id") and f.get("text")
            ],
        )
        for h in item.get("hooks", [])
        if isinstance(h, dict) and h.get("id") and h.get("label") and h.get("target_id")
    ]
    return WalkthroughStep(
        id=str(item.get("id", "")),
        short_title=str(item.get("short_title", item.get("title", ""))),
        title=str(item.get("title", "")),
        body=str(item.get("body", "")),
        habit=str(item.get("habit", "")),
        tip=str(item.get("tip", "")),
        contradiction_tip=str(item.get("contradiction_tip", "")),
        loop_note=str(item.get("loop_note", "")),
        ai_off_note=str(item.get("ai_off_note", "")),
        show_where_label=str(item.get("show_where_label", "")),
        target_id=str(item.get("target_id", "")),
        before_actions=actions,
        hooks=hooks,
        checklist=checks,
    )


def _fallback_spec(path: str, errors: list[str]) -> WalkthroughSpec:
    return WalkthroughSpec(
        id="core.walkthrough.research",
        title="Guided Research Walkthrough",
        disclaimer="Walkthrough content could not be loaded. Check the YAML file for formatting errors.",
        labels={"show_where": "Show me where", "prev": "← Back", "next": "Next →", "reset": "Reset"},
        steps=[
            WalkthroughStep(
                id="fallback",
                short_title="Content error",
                title="Walkthrough content unavailable",
                body="\n\n".join(errors) or "Unable to read research_walkthrough.yaml.",
            )
        ],
        source_path=path,
        errors=errors,
    )
