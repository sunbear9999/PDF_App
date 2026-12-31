"""
core/help/walkthrough_validation.py

Checks a walkthrough definition before it is used. A definition is data: it can name approved
actions, events, conditions and targets, and nothing else. Pure Python.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from core.help.action_executor import ApprovedActionExecutor
from core.help.guidance import ADVANCE_NEXT, is_valid_advance
from core.help.walkthrough_counts import COUNTS, TEXTS
from core.help.walkthrough_events import EVENTS
from core.help.walkthrough_models import CONTEXTS, DRAFT, EXAMPLE_PROJECT, READY, ROUTE_KINDS

_REQUIRED_TOP_KEYS = ("id", "title", "steps")
_REQUIRED_STEP_KEYS = ("id", "title", "body")
_ID = re.compile(r"[A-Za-z0-9_.-]+")
STATUSES = (READY, DRAFT)


def with_aliases(item: Any) -> Any:
    """``text`` and ``target`` are the short names of ``body`` and ``target_id``."""
    if not isinstance(item, dict):
        return item
    item = dict(item)
    for short, full in (("text", "body"), ("target", "target_id")):
        if short in item and full not in item:
            item[full] = item.pop(short)
    return item


def validate_walkthrough_data(data: Any, known_targets: Optional[set[str]] = None) -> list[str]:
    """Return a list of schema error strings; empty list means valid."""
    if not isinstance(data, dict):
        return ["Top-level YAML document must be a mapping."]
    errors = [f"Missing required top-level key: '{key}'." for key in _REQUIRED_TOP_KEYS if not data.get(key)]
    if data.get("id") and not _ID.fullmatch(str(data["id"])):
        errors.append(f"id '{data['id']}' may only use letters, digits, '.', '_' and '-'.")
    if "labels" in data and not isinstance(data["labels"], dict):
        errors.append("'labels' must be a mapping of key -> string.")
    for key in ("requires", "prerequisites", "help"):
        if not _is_text_list(data.get(key, [])):
            errors.append(f"'{key}' must be a list of ids.")
    for key in ("minutes", "order"):
        if not isinstance(data.get(key, 0), int):
            errors.append(f"'{key}' must be a whole number.")
    if data.get("context", CONTEXTS[0]) not in CONTEXTS:
        errors.append(f"'context' must be one of {', '.join(CONTEXTS)}.")
    if data.get("status", READY) not in STATUSES:
        errors.append("'status' must be ready or draft.")

    steps = data.get("steps")
    if not isinstance(steps, list) or not steps:
        errors.append("'steps' must be a non-empty list.")
        return errors
    seen: set[str] = set()
    steps = [with_aliases(step) for step in steps]
    for idx, step in enumerate(steps):
        errors.extend(_validate_step(step, idx, seen, known_targets))
        if isinstance(step, dict) and step.get("object") and data.get("context") != EXAMPLE_PROJECT:
            errors.append(f"Step '{step.get('id')}' names an object, which needs 'context: {EXAMPLE_PROJECT}'.")
    return errors + _validate_jumps([step for step in steps if isinstance(step, dict)])


def _is_text_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(entry, str) and entry for entry in value)


def _validate_jumps(steps: list[dict]) -> list[str]:
    """``next`` and ``without.go_to`` lead to a step a user can reach."""
    errors = []
    status = {str(step.get("id", "")): step.get("status", READY) for step in steps}
    for step in steps:
        without = step.get("without") if isinstance(step.get("without"), dict) else {}
        for field, wanted in (("next", step.get("next")), ("without.go_to", without.get("go_to"))):
            if not wanted:
                continue
            if wanted not in status:
                errors.append(f"Step '{step.get('id')}' {field} names an unknown step '{wanted}'.")
            elif status[wanted] == DRAFT and step.get("status", READY) != DRAFT:
                errors.append(f"Step '{step.get('id')}' {field} leads to the draft step '{wanted}'.")
    return errors


def _validate_step(step: Any, idx: int, seen: set[str], known_targets: Optional[set[str]]) -> list[str]:
    if not isinstance(step, dict):
        return [f"Step #{idx} must be a mapping."]
    sid = str(step.get("id", "")).strip()
    name = f"Step '{sid or idx}'"
    errors = [f"Step #{idx} ({sid or '?'}) missing non-empty string '{key}'."
              for key in _REQUIRED_STEP_KEYS if not isinstance(step.get(key), str) or not step[key].strip()]
    if sid:
        if sid in seen:
            errors.append(f"Duplicate step id: '{sid}'.")
        if not _ID.fullmatch(sid):
            errors.append(f"Step id '{sid}' may only use letters, digits, '.', '_' and '-'.")
        seen.add(sid)
    if step.get("status", READY) not in STATUSES:
        errors.append(f"{name} status must be ready or draft.")
    errors += _validate_checklist(step.get("checklist", []), name)
    errors += _validate_actions(step.get("before_actions", []), name)
    errors += _validate_done(step.get("done_when"), name, known_targets)
    errors += _validate_without(step.get("without"), name)
    for key in ("needs", "hints"):
        if not _is_text_list(step.get(key, [])):
            errors.append(f"{name} {key} must be a list of {'capability ids' if key == 'needs' else 'texts'}.")
    if not isinstance(step.get("internet", False), bool):
        errors.append(f"{name} internet must be true or false.")
    target_id = step.get("target_id", "")
    if target_id and known_targets is not None and target_id not in known_targets:
        errors.append(f"{name} references unknown target_id '{target_id}'.")
    hooks = step.get("hooks", [])
    if not isinstance(hooks, list):
        return errors + [f"{name} hooks must be a list."]
    seen_hooks: set[str] = set()
    for h_idx, hook in enumerate(hooks):
        errors += _validate_hook(hook, name, h_idx, seen_hooks, known_targets)
    return errors


def _validate_checklist(checklist: Any, name: str) -> list[str]:
    if not isinstance(checklist, list):
        return [f"{name} checklist must be a list."]
    errors, seen = [], set()
    for idx, item in enumerate(checklist):
        if not isinstance(item, dict) or not item.get("id") or not item.get("label"):
            errors.append(f"{name} checklist item #{idx} needs 'id' and 'label'.")
            continue
        if str(item["id"]) in seen:
            errors.append(f"{name} has duplicate checklist id '{item['id']}'.")
        seen.add(str(item["id"]))
    return errors


def _validate_actions(actions: Any, name: str) -> list[str]:
    if not isinstance(actions, list):
        return [f"{name} before_actions must be a list."]
    errors = []
    for idx, action in enumerate(actions):
        if not isinstance(action, dict):
            errors.append(f"{name} before_actions[{idx}] must be a mapping.")
        elif action.get("type", "") not in ApprovedActionExecutor.APPROVED_TYPES:
            errors.append(f"{name} before_actions[{idx}] has unapproved type '{action.get('type', '')}'.")
    return errors


def done_routes(value: Any) -> tuple[list[Any], bool]:
    """(routes, every) of a ``done_when``: one route, ``any: [...]`` or ``all: [...]``."""
    if isinstance(value, dict) and ("any" in value or "all" in value):
        return value.get("any", value.get("all")), "all" in value
    return ([value] if value else []), False


def _validate_done(value: Any, name: str, known_targets: Optional[set[str]]) -> list[str]:
    if isinstance(value, dict) and "any" in value and "all" in value:
        return [f"{name} done_when uses either 'any' or 'all', not both."]
    routes, _every = done_routes(value)
    if not isinstance(routes, list) or (value is not None and not routes):
        return [f"{name} done_when must hold at least one route."]
    errors = []
    for route in routes:
        if not isinstance(route, dict) or len(route) != 1 or next(iter(route)) not in ROUTE_KINDS:
            errors.append(f"{name} done_when: each route is one of {', '.join(ROUTE_KINDS)} with a name.")
            continue
        kind, wanted = next(iter(route.items()))
        if not isinstance(wanted, str) or not wanted:
            errors.append(f"{name} done_when: '{kind}' needs a name.")
        elif kind == "event" and wanted not in EVENTS:
            errors.append(f"{name} done_when names an unknown event '{wanted}'.")
        elif kind == "more" and wanted not in COUNTS:
            errors.append(f"{name} done_when names an unknown count '{wanted}'.")
        elif kind == "changed" and wanted not in TEXTS:
            errors.append(f"{name} done_when names an unknown text '{wanted}'.")
        elif kind in ("click", "type") and known_targets is not None and wanted not in known_targets:
            errors.append(f"{name} done_when references unknown target_id '{wanted}'.")
    return errors


def _validate_without(value: Any, name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, dict) or not value.get("capability"):
        return [f"{name} without needs a 'capability'."]
    if not (value.get("text") or value.get("go_to")):
        return [f"{name} without needs a 'text' or a 'go_to' step."]
    return []


def _validate_hook(hook: Any, name: str, h_idx: int, seen: set[str], known_targets: Optional[set[str]]) -> list[str]:
    if not isinstance(hook, dict):
        return [f"{name} hooks[{h_idx}] must be a mapping."]
    hid = str(hook.get("id", "")).strip()
    if not hid or not hook.get("label") or not hook.get("target_id"):
        return [f"{name} hooks[{h_idx}] needs 'id', 'label', and 'target_id'."]
    label, errors = f"{name} hook '{hid}'", []
    if hid in seen:
        errors.append(f"{name} has duplicate hook id '{hid}'.")
    seen.add(hid)
    if known_targets is not None and hook["target_id"] not in known_targets:
        errors.append(f"{label} references unknown target_id '{hook['target_id']}'.")
    errors += _validate_actions(hook.get("before_actions", []), label)
    if not is_valid_advance(hook.get("advance", ADVANCE_NEXT)):
        errors.append(f"{label} has unknown advance '{hook.get('advance')}'.")
    follow_ups = hook.get("then", [])
    if not isinstance(follow_ups, list):
        return errors + [f"{label} then must be a list."]
    for idx, item in enumerate(follow_ups):
        if not isinstance(item, dict) or not item.get("target_id") or not item.get("text"):
            errors.append(f"{label} then[{idx}] needs 'target_id' and 'text'.")
        elif not is_valid_advance(item.get("advance", ADVANCE_NEXT)):
            errors.append(f"{label} then[{idx}] has unknown advance.")
        elif known_targets is not None and item["target_id"] not in known_targets:
            errors.append(f"{label} then[{idx}] references unknown target_id.")
    return errors
