"""
core/help/walkthrough_registry.py

Every guided walkthrough: the built-in files, those of plugins, and tutorials registered the
older way through ``TutorialRegistry``. Drafts and features this version leaves out are never
returned, so no list, link or menu can reach them. Developers see drafts with
``PAPYRUS_WALKTHROUGH_DRAFTS=1``; those about the example project also whenever Papyrus runs from its
source folder, marked "(draft)", so that the author can review them.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import replace
from typing import Any, Callable, NamedTuple, Optional

from core.help.categories import WALKTHROUGH_CATEGORIES as CATEGORIES
from core.help.models import TutorialDefinition
from core.help.walkthrough_loader import load_walkthrough_file, parse_walkthrough
from core.help.walkthrough_models import DRAFT, EXAMPLE_PROJECT, READY, WalkthroughSpec, WalkthroughStep
from core.help.walkthrough_validation import validate_walkthrough_data
from core.registries import release_availability

log = logging.getLogger(__name__)

DRAFTS_ENV = "PAPYRUS_WALKTHROUGH_DRAFTS"
PLUGINS = "From plugins"


class Problem(NamedTuple):
    name: str                       # file or walkthrough id
    plugin_id: str
    errors: tuple[str, ...]


def drafts_shown() -> bool:
    return os.environ.get(DRAFTS_ENV, "") == "1"


def published(spec: WalkthroughSpec) -> Optional[WalkthroughSpec]:
    """What a user may see of ``spec``: no draft steps, and None for a draft or a feature left out."""
    if not release_availability.is_available(spec.release):
        return None
    if drafts_shown():
        return spec
    steps = [step for step in spec.steps if step.status != DRAFT]
    if spec.status == DRAFT or not steps:
        return None
    return spec if len(steps) == len(spec.steps) else replace(spec, steps=steps)


def from_tutorial(tutorial: TutorialDefinition) -> WalkthroughSpec:
    """A tutorial of the older registry, playable in the same dock."""
    steps = []
    for number, step in enumerate(tutorial.steps, start=1):
        heading = re.match(r"\s*#+\s*(.+)\n+", step.text)
        title = heading.group(1).strip() if heading else f"Step {number}"
        steps.append(WalkthroughStep(
            id=step.id, short_title=title, title=title, target_id=step.target_id, skippable=True,
            body=step.text[heading.end():] if heading else step.text, before_actions=list(step.before_actions)))
    return WalkthroughSpec(
        id=tutorial.id, title=tutorial.title, version=tutorial.version, steps=steps, minutes=tutorial.estimated_minutes,
        category=tutorial.category if tutorial.category in CATEGORIES else PLUGINS, release=tutorial.release,
        prerequisites=list(tutorial.prerequisites), help=list(tutorial.related_help_topics), plugin_id=tutorial.plugin_id)


class WalkthroughRegistry:
    def __init__(self, tutorials=None) -> None:
        self._specs: dict[str, WalkthroughSpec] = {}
        self._tutorials = tutorials
        self.problems: list[Problem] = []
        # Set by PapyrusCore: a walkthrough about a hidden capability is not offered.
        self.capability_hidden: Callable[[str], bool] = lambda _capability_id: False
        self.capability_known: Callable[[str], bool] = lambda _capability_id: True
        self.example_included: Callable[[], bool] = lambda: False
        self.example_drafts = False         # True in the author's source folder, never in a packaged program

    # ------------------------------------------------------------- filling

    def load_folder(self, folder: str) -> None:
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if not name.endswith(".yaml"):
                continue
            spec, errors = load_walkthrough_file(os.path.join(folder, name))
            if spec is None:
                self._report(name, "", errors)
            else:
                self._add(spec)

    def register_data(self, data: Any, plugin_id: str = "") -> bool:
        """Add a definition in the YAML form. A bad one is reported and skipped, never half used."""
        errors = validate_walkthrough_data(data)
        name = str(data.get("id", "") or "unnamed") if isinstance(data, dict) else "unnamed"
        if not errors and plugin_id and not name.startswith(f"{plugin_id}."):
            errors = [f"Its id must start with '{plugin_id}.'."]
        spec = None if errors else parse_walkthrough(data)
        if spec is not None:
            named = [*spec.requires, *(step.without.capability for step in spec.steps if step.without is not None),
                     *(item for step in spec.steps for item in step.needs or [])]
            errors = [f"It needs the unknown capability '{item}'." for item in named if not self.capability_known(item)]
        if errors:
            self._report(name, plugin_id, errors)
            return False
        if plugin_id and not data.get("category"):
            spec.category = PLUGINS
        spec.plugin_id = plugin_id
        return self._add(spec)

    def register_file(self, path: str, plugin_id: str) -> bool:
        from core.help.walkthrough_loader import read_yaml
        try:
            data = read_yaml(path)
        except Exception as exc:
            self._report(os.path.basename(path), plugin_id, [f"The file could not be read: {exc}"])
            return False
        return self.register_data(data, plugin_id)

    def _add(self, spec: WalkthroughSpec) -> bool:
        if spec.id in self._specs:
            owner = self._specs[spec.id].plugin_id or "Papyrus"
            self._report(spec.id, spec.plugin_id, [f"The id '{spec.id}' is already used by {owner}."])
            return False
        self._specs[spec.id] = spec
        return True

    def _report(self, name: str, plugin_id: str, errors: list[str]) -> None:
        log.error("Walkthrough %s%s skipped: %s", name, f" of plugin {plugin_id}" if plugin_id else "", "; ".join(errors))
        self.problems.append(Problem(name, plugin_id, tuple(errors)))

    def remove_by_plugin(self, plugin_id: str) -> None:
        if not plugin_id:
            return
        self._specs = {key: spec for key, spec in self._specs.items() if spec.plugin_id != plugin_id}
        self.problems = [problem for problem in self.problems if problem.plugin_id != plugin_id]

    # ------------------------------------------------------------- reading

    def all(self) -> list[WalkthroughSpec]:
        """Everything registered, drafts included; for checks, not for users."""
        return list(self._specs.values())

    def get(self, walkthrough_id: str) -> Optional[WalkthroughSpec]:
        spec = self._specs.get(walkthrough_id)
        if spec is None and self._tutorials is not None:
            tutorial = self._tutorials.get(walkthrough_id)
            spec = from_tutorial(tutorial) if tutorial is not None else None
        if spec is not None and spec.status == DRAFT and spec.context == EXAMPLE_PROJECT and self.example_drafts:
            spec = replace(spec, status=READY, title=f"{spec.title} (draft)")
        spec = published(spec) if spec is not None else None
        if spec is None or any(self.capability_hidden(item) for item in spec.requires):
            return None
        return None if spec.context == EXAMPLE_PROJECT and not self.example_included() else spec

    def listed(self) -> list[WalkthroughSpec]:
        """What to offer, in reading order."""
        older = [t.id for t in self._tutorials.all_tutorials()] if self._tutorials is not None else []
        found = [self.get(key) for key in dict.fromkeys([*self._specs, *older])]
        return sorted((spec for spec in found if spec is not None and spec.steps),
                      key=lambda spec: (category_order(spec.category), spec.category, spec.order, spec.title))

    def search(self, query: str) -> list[WalkthroughSpec]:
        words = query.lower().split()
        return [spec for spec in self.listed() if all(word in _words(spec) for word in words)]


def category_order(category: str) -> int:
    return CATEGORIES.index(category) if category in CATEGORIES else len(CATEGORIES)


def _words(spec: WalkthroughSpec) -> str:
    return " ".join([spec.title, spec.subtitle, spec.category, spec.outcome, spec.level,
                     *(step.title for step in spec.steps)]).lower()
