"""
core/help/walkthrough_loader.py

Reads walkthrough files (``core/help/content/walkthroughs/*.yaml``). No Qt imports.
Malformed or missing files are logged and never stop Papyrus from starting.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

import yaml

from core.help.action_executor import ApprovedActionExecutor
from core.help.guidance import ADVANCE_NEXT, normalized_advance
from core.help.markup import show_labels
from core.help.walkthrough_models import (
    READY, DoneRoute, DoneWhen, WalkthroughChecklistItem, WalkthroughFollowUp, WalkthroughHook, WalkthroughSpec,
    WalkthroughStep, WithoutCapability,
)
from core.help.walkthrough_validation import done_routes, validate_walkthrough_data, with_aliases

log = logging.getLogger(__name__)

WALKTHROUGHS_DIR = os.path.join(os.path.dirname(__file__), "content", "walkthroughs")
DEFAULT_WALKTHROUGH_PATH = os.path.join(WALKTHROUGHS_DIR, "research_walkthrough.yaml")
RESEARCH_ID = "core.walkthrough.research"
EXAMPLE_ID = "core.walkthrough.example_project"

_TEXT_FIELDS = ("habit", "tip", "contradiction_tip", "loop_note", "ai_off_note", "show_where_label", "target_id",
                "next", "help", "object")


def read_yaml(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return yaml.load(handle, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))      # the same rules, faster


def parse_walkthrough(raw: dict[str, Any], path: str = "", errors: Optional[list[str]] = None) -> WalkthroughSpec:
    """Build a spec from a mapping that passed validation, or nearly did."""
    optional = {key: show_labels(str(raw[key])) for key in (
        "subtitle", "disclaimer_title", "disclaimer", "example_topic_label", "example_topic", "category", "level",
        "context", "outcome", "status", "release") if raw.get(key)}
    numbers = {key: raw[key] for key in ("minutes", "order") if isinstance(raw.get(key), int)}
    lists = {key: [str(entry) for entry in raw[key]] for key in ("requires", "prerequisites", "help")
             if isinstance(raw.get(key), list)}
    labels = raw.get("labels") if isinstance(raw.get("labels"), dict) else {}
    return WalkthroughSpec(
        id=str(raw.get("id", RESEARCH_ID)), title=str(raw.get("title", "Guided Walkthrough")),
        version=str(raw.get("version", "1.0")), labels={str(k): str(v) for k, v in labels.items()},
        steps=[_parse_step(with_aliases(item)) for item in raw.get("steps", []) if isinstance(item, dict)],
        source_path=path, errors=list(errors or []), **optional, **numbers, **lists)


def load_walkthrough_file(path: str) -> tuple[Optional[WalkthroughSpec], list[str]]:
    """(spec, problems). A file with any problem is not used, so users never meet a broken step."""
    try:
        raw = read_yaml(path)
    except Exception as exc:
        return None, [f"The file could not be read: {exc}"]
    errors = validate_walkthrough_data(raw)
    return (None, errors) if errors else (parse_walkthrough(raw, path), [])


def load_research_walkthrough(path: Optional[str] = None) -> WalkthroughSpec:
    """The Guided Research Walkthrough. Never raises: a spec with ``errors`` explains what is wrong."""
    from core.help.walkthrough_registry import published
    target_path = path or DEFAULT_WALKTHROUGH_PATH
    if not os.path.exists(target_path):
        return _fallback_spec(target_path, [f"Walkthrough file not found: {target_path}"])
    try:
        raw = read_yaml(target_path)
    except Exception as exc:
        return _fallback_spec(target_path, [f"Failed to parse walkthrough YAML: {exc}"])
    errors = validate_walkthrough_data(raw)
    if errors:
        log.warning("Walkthrough YAML validation warnings (%s): %s", target_path, errors)
        if not isinstance(raw, dict) or not isinstance(raw.get("steps"), list):
            return _fallback_spec(target_path, errors)
    spec = parse_walkthrough(raw, target_path, errors)
    return published(spec) or _fallback_spec(target_path, errors or ["This walkthrough is not finished yet."])


def _parse_step(item: dict[str, Any]) -> WalkthroughStep:
    title = str(item.get("title", ""))
    without = item.get("without") if isinstance(item.get("without"), dict) else None
    routes, every = done_routes(item.get("done_when"))
    return WalkthroughStep(
        id=str(item.get("id", "")), short_title=str(item.get("short_title") or title), title=title,
        body=show_labels(str(item.get("body", ""))),
        before_actions=_approved(item.get("before_actions")),
        hooks=[_parse_hook(hook) for hook in item.get("hooks") or []
               if isinstance(hook, dict) and hook.get("id") and hook.get("label") and hook.get("target_id")],
        checklist=[WalkthroughChecklistItem(id=str(c["id"]), label=str(c["label"])) for c in item.get("checklist") or []
                   if isinstance(c, dict) and c.get("id") and c.get("label")],
        done_when=DoneWhen(tuple(DoneRoute(*next(iter(route.items()))) for route in routes or []
                                 if isinstance(route, dict) and len(route) == 1), every),
        without=WithoutCapability(**{key: show_labels(str(without.get(key, ""))) for key in ("capability", "text", "go_to", "label")})
        if without else None,
        needs=[str(name) for name in item["needs"]] if isinstance(item.get("needs"), list) else None,
        internet=bool(item.get("internet", False)), hints=[show_labels(str(hint)) for hint in item.get("hints") or []],
        skippable=bool(item.get("skippable", True)), status=str(item.get("status", READY)),
        **{key: show_labels(str(item.get(key) or "")) for key in _TEXT_FIELDS})


def _approved(actions: Any) -> list[dict[str, Any]]:
    return [dict(action) for action in actions or []
            if isinstance(action, dict) and action.get("type") in ApprovedActionExecutor.APPROVED_TYPES]


def _parse_hook(hook: dict[str, Any]) -> WalkthroughHook:
    return WalkthroughHook(
        id=str(hook["id"]), label=str(hook["label"]), target_id=str(hook["target_id"]),
        spotlight_text=show_labels(str(hook.get("spotlight_text", ""))), before_actions=_approved(hook.get("before_actions")),
        ai_only=bool(hook.get("ai_only", False)), advance=normalized_advance(hook.get("advance", ADVANCE_NEXT)),
        then=[WalkthroughFollowUp(str(f["target_id"]), show_labels(str(f["text"])), normalized_advance(f.get("advance", ADVANCE_NEXT)))
              for f in hook.get("then") or [] if isinstance(f, dict) and f.get("target_id") and f.get("text")])


def _fallback_spec(path: str, errors: list[str]) -> WalkthroughSpec:
    log.warning("Walkthrough not available (%s): %s", path, errors)
    return WalkthroughSpec(
        id=RESEARCH_ID,
        title="Guided Research Walkthrough",
        disclaimer="Walkthrough content could not be loaded. Check the YAML file for formatting errors.",
        steps=[WalkthroughStep(id="fallback", short_title="Content error", title="Walkthrough content unavailable",
                               body="\n\n".join(errors) or "Unable to read research_walkthrough.yaml.")],
        source_path=path,
        errors=errors,
    )
