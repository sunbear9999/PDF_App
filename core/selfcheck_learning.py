"""Self-check: help pages and tutorials are complete, and nothing unfinished or hidden can be reached.

The release rules this enforces: no draft step is reachable, no link leads nowhere, and features
that ``release_availability`` hides are not offered. A developer's own settings do not count.
"""
from __future__ import annotations

import os
from typing import Any, Iterator

MIN_PAGES, MIN_TUTORIALS = 1, 1            # a build holds all of them or none: main.spec takes whole folders


def learning_check() -> str:
    from core.help.walkthrough_registry import DRAFTS_ENV
    from core.registries.release_availability import ENV
    kept = {name: os.environ.pop(name) for name in (DRAFTS_ENV, ENV) if name in os.environ}
    try:
        pages, tutorials, capabilities = _load()
        problems = learning_problems(pages, tutorials, capabilities)
    finally:
        os.environ.update(kept)
    if problems:
        raise RuntimeError("; ".join(problems))
    return f"{len(pages.listed())} pages, {len(tutorials.listed())} tutorials"


def _load() -> tuple[Any, Any, Any]:
    from core.help.content_loader import load_builtin_topics
    from core.help.help_registry import HelpRegistry
    from core.help.walkthrough_loader import WALKTHROUGHS_DIR
    from core.help.walkthrough_registry import WalkthroughRegistry
    from types import SimpleNamespace
    from core.registries.capability_registry import CapabilityRegistry
    from core.registries.intelligence_stage_registry import builtin_stage_specs
    from core.services.system.capability_builtins import register_builtin_capabilities
    pages, tutorials, capabilities = HelpRegistry(), WalkthroughRegistry(), CapabilityRegistry()
    load_builtin_topics(pages)
    tutorials.load_folder(WALKTHROUGHS_DIR)
    tutorials.example_included = _example_included
    register_builtin_capabilities(capabilities, SimpleNamespace(all=builtin_stage_specs))
    return pages, tutorials, capabilities


def _example_included() -> bool:
    from core.services.example_project.bundle import ExampleError, read_bundle
    try:
        return bool(read_bundle())
    except ExampleError:
        return False


def learning_problems(pages: Any, tutorials: Any, capabilities: Any) -> list[str]:
    problems = [f"{item.name}: {'; '.join(item.errors)}" for item in tutorials.problems]
    if len(pages.listed()) < MIN_PAGES or len(tutorials.listed()) < MIN_TUTORIALS:
        problems.append(f"only {len(pages.listed())} help pages and {len(tutorials.listed())} tutorials")
    known = {spec.id for spec in tutorials.all()}
    for page in pages.all_topics():
        problems += [f"{page.id}: {text}" for text in _page_problems(page, pages, known, capabilities)]
    for spec in tutorials.all():
        problems += [f"{spec.id}: {text}" for text in _tutorial_problems(spec, tutorials, pages, known, capabilities)]
    return problems


def _page_problems(page: Any, pages: Any, known: set[str], capabilities: Any) -> Iterator[str]:
    from core.help import markup
    links = [(scheme, name) for scheme, name in markup.LINK.findall(page.body)]
    for name in [*page.related_topics, *(name for scheme, name in links if scheme == "topic")]:
        if pages.get(name) is None:
            yield f"links to the missing page '{name}'"
    for name in [*page.tutorial_ids, *(name for scheme, name in links if scheme == "tutorial")]:
        if name not in known:
            yield f"links to the missing tutorial '{name}'"
    for name in markup.missing_images(page.body):
        yield f"shows the missing picture '{name}'"
    for name in page.capabilities:
        if capabilities.get(name) is None:
            yield f"names the unknown feature '{name}'"


def _tutorial_problems(spec: Any, tutorials: Any, pages: Any, known: set[str], capabilities: Any) -> Iterator[str]:
    from core.help.markup import LINK, missing_images
    from core.help.walkthrough_models import DRAFT
    from core.registries.release_availability import is_available
    offered = tutorials.get(spec.id)
    if offered is not None:
        if offered.status == DRAFT or any(step.status == DRAFT for step in offered.steps):
            yield "a draft can be reached"
        if not is_available(offered.release):
            yield "belongs to a hidden feature but is offered"
    for name in [*spec.help, *(step.help for step in spec.steps if step.help)]:
        if pages.get(name) is None:
            yield f"names the missing page '{name}'"
    for step in (offered.steps if offered is not None else []):
        for scheme, name in LINK.findall(" ".join((step.body, step.tip, *step.hints))):
            if scheme == "tutorial" and tutorials.get(name) is None:
                yield f"step '{step.id}' leads to '{name}', which is unfinished, hidden or missing"
            if scheme == "topic" and pages.get(name) is None:
                yield f"step '{step.id}' links to the missing page '{name}'"
    for step in spec.steps:
        for name in missing_images(step.body):
            yield f"shows the missing picture '{name}'"
    for name in spec.prerequisites:
        if name not in known:
            yield f"names the missing tutorial '{name}'"
    for name in [*spec.requires, *(step.without.capability for step in spec.steps if step.without is not None)]:
        if capabilities.get(name) is None:
            yield f"names the unknown feature '{name}'"
