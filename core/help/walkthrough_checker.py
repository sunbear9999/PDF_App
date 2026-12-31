"""
core/help/walkthrough_checker.py

Finds what validation alone cannot: a target, help page, capability or condition that a
walkthrough names and Papyrus does not have, and misspelled fields. For authors and the release
check; the app itself does not use it. It reads the interface's source files, so it needs a source
checkout: ``python -m tools.walkthroughs check <file>``.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Iterable

from core.help.markup import missing_images
from core.help.walkthrough_conditions import CONDITIONS, FAMILIES
from core.help.walkthrough_loader import WALKTHROUGHS_DIR, load_walkthrough_file, read_yaml
from core.help.walkthrough_models import DRAFT, WalkthroughSpec, WalkthroughStep
from core.help.walkthrough_validation import with_aliases

ROOT = Path(__file__).resolve().parents[2]
_NOT_IN_FILES = {"errors", "source_path", "plugin_id"}
_LINK = re.compile(r"\]\((topic|tutorial):([^)\s]+)\)")
_REGISTERS = ("ui_target_registry", "install_guidance")


@dataclass
class Known:
    """Every name a walkthrough may use."""
    targets: set[str] = field(default_factory=set)
    target_prefixes: tuple[str, ...] = ()
    topics: set[str] = field(default_factory=set)
    capabilities: set[str] = field(default_factory=set)
    walkthroughs: set[str] = field(default_factory=set)
    docks: set[str] = field(default_factory=set)
    objects: set[str] | None = None         # of the bundled example; None: there is no example yet

    def has_target(self, target_id: str) -> bool:
        return target_id in self.targets or target_id.startswith(self.target_prefixes or ("\0",))

    @staticmethod
    def has_condition(name: str) -> bool:
        prefix, _, argument = name.partition(".")
        return name in CONDITIONS or prefix in FAMILIES and bool(argument)


def known_names() -> Known:
    from core.help.content_loader import load_builtin_topics
    from core.help.help_registry import HelpRegistry
    from core.registries.capability_registry import CapabilityRegistry
    from core.services.system.capability_builtins import register_builtin_capabilities
    topics, capabilities = HelpRegistry(), CapabilityRegistry()
    load_builtin_topics(topics)
    register_builtin_capabilities(capabilities)
    targets, prefixes = _targets_in(ROOT / "gui")
    pages = topics.all_topics()
    return Known(targets, prefixes, {t.id for t in pages} | {old for t in pages for old in t.replaces},
                 {spec.id for spec in capabilities.all()},
                 {str(read_yaml(str(path)).get("id")) for path in Path(WALKTHROUGHS_DIR).glob("*.yaml")},
                 _docks_in(ROOT / "gui" / "managers" / "dock_registry.py"), _example_objects())


def _example_objects() -> set[str] | None:
    from core.services.example_project.bundle import ExampleError, object_names, read_bundle
    try:
        return set(object_names(read_bundle().folder))
    except ExampleError:
        return None


def _targets_in(folder: Path) -> tuple[set[str], tuple[str, ...]]:
    """Names in the files that register targets. ``f"research.tab_button.{i}"`` counts as a prefix."""
    names, prefixes = set(), set()
    for path in folder.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if not any(word in source for word in _REGISTERS):
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and _looks_like_id(node.value):
                names.add(node.value)
            elif isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
                start = str(node.values[0].value)
                if start.endswith(".") and _looks_like_id(start[:-1]):
                    prefixes.add(start)
    return names, tuple(sorted(prefixes))


def _looks_like_id(text: str) -> bool:
    return "." in text and all(part.isidentifier() for part in text.split("."))


def _docks_in(path: Path) -> set[str]:
    calls = (node for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(node, ast.Call))
    return {call.args[0].value for call in calls if getattr(call.func, "id", "") == "DockDefinition"
            and call.args and isinstance(call.args[0], ast.Constant)} | {"source_viewer", "workspace"}


# ------------------------------------------------------------------ checking

def check_file(path: str, known: Known) -> list[str]:
    spec, errors = load_walkthrough_file(path)
    if spec is None:
        return errors
    return _unknown_fields(read_yaml(path)) + check_spec(spec, known)


def check_spec(spec: WalkthroughSpec, known: Known) -> list[str]:
    problems = [f"help names an unknown page '{name}'." for name in spec.help if name not in known.topics]
    problems += [f"requires names an unknown capability '{name}'." for name in spec.requires
                 if name not in known.capabilities]
    problems += [f"prerequisites names an unknown walkthrough '{name}'." for name in spec.prerequisites
                 if name not in known.walkthroughs]
    return problems + [f"Step '{step.id}' {text}" for step in spec.steps
                       for text in _check_step(replace(step, status=DRAFT) if spec.status == DRAFT else step, known)]


# Controls that do nothing without a model, and the capability a step at them has to name.
MODEL_INPUTS = {"chat.input": "ai.chat", "brainstorm.input": "ai.brainstorm", "search.input_goal": "ai.search_terms"}


def _check_step(step: WalkthroughStep, known: Known) -> Iterable[str]:
    wanted = {step.target_id, *(hook.target_id for hook in step.hooks),
              *(item.target_id for hook in step.hooks for item in hook.then),
              *(route.name for route in step.done_when.routes if route.kind in ("click", "type"))}
    for name in sorted(wanted - {""}):
        if not known.has_target(name):
            yield f"names an unknown target '{name}'."
    for name in missing_images(step.body):
        yield f"shows the picture '{name}', which does not exist."
    for kind, name in _LINK.findall(" ".join((step.body, step.tip, *step.hints))):
        if name not in (known.topics if kind == "topic" else known.walkthroughs):
            yield f"links to an unknown {'page' if kind == 'topic' else 'walkthrough'} '{name}'."
    for route in step.done_when.routes:
        if route.kind == "condition" and not known.has_condition(route.name):
            yield f"waits for an unknown condition '{route.name}'."
    if step.help and step.help not in known.topics:
        yield f"names an unknown help page '{step.help}'."
    if step.object and known.objects is None and step.status != DRAFT:
        yield f"shows the object '{step.object}', but there is no built example project."
    if step.object and known.objects is not None and step.object not in known.objects:
        yield f"shows an unknown object '{step.object}' (see assets/example_project/objects.json)."
    if step.without is not None and step.without.capability not in known.capabilities:
        yield f"names an unknown capability '{step.without.capability}'."
    for name in step.needs or []:
        if name not in known.capabilities:
            yield f"needs an unknown capability '{name}'."
    if step.target_id in MODEL_INPUTS and not step.required:
        yield f"uses '{step.target_id}', which needs a model, but does not say so ('needs: [{MODEL_INPUTS[step.target_id]}]')."
    for action in [*step.before_actions, *(action for hook in step.hooks for action in hook.before_actions)]:
        if action.get("dock_id") and action["dock_id"] not in known.docks:
            yield f"opens an unknown dock '{action['dock_id']}'."


def _unknown_fields(raw: dict) -> list[str]:
    top = {item.name for item in fields(WalkthroughSpec)} - _NOT_IN_FILES
    step_fields = {item.name for item in fields(WalkthroughStep)}
    problems = [f"Unknown field '{key}'." for key in raw if key not in top]
    for step in raw["steps"]:
        problems += [f"Step '{step['id']}' has an unknown field '{key}'." for key in with_aliases(step)
                     if key not in step_fields]
    return problems


def drafts_in(spec: WalkthroughSpec) -> list[str]:
    """Step ids that users do not see yet; all of them when the walkthrough itself is a draft."""
    return [step.id for step in spec.steps if DRAFT in (spec.status, step.status)]
