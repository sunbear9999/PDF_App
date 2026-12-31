"""
core/help/walkthrough_conditions.py

Conditions about the open project that a step may wait for. They are asked about once a second
while a step is on screen, so each must be cheap: no more than one indexed row.
``gui/help/guidance_targets.py`` adds those about docks and tabs.
"""
from __future__ import annotations

from core.help.ui_target_registry import UITargetRegistry
from core.help.walkthrough_counts import project_count

PROJECT_OPEN = "project.open"
EXAMPLE_OPEN = "example_project.open"
TAG_FOLDERS = "explorer.tag_folders_on"       # registered by gui/help/feature_targets.py
CONDITIONS = (PROJECT_OPEN, EXAMPLE_OPEN, TAG_FOLDERS, "project.has_sources", "project.has_highlights", "project.has_findings")
_FINDINGS = "SELECT EXISTS (SELECT 1 FROM intelligence_artifacts)"
CAPABILITY = "capability"           # capability.<capability id>: installed, chosen and ready
FAMILIES = (CAPABILITY, "dock_open", "window_open", "research_tab", "intel_view")


def install_core_conditions(targets: UITargetRegistry, project_manager, capability_service, example_project) -> None:
    targets.register_condition(PROJECT_OPEN, lambda: bool(project_manager.project_filepath))
    targets.register_condition(EXAMPLE_OPEN, example_project.is_open)
    targets.register_condition("project.has_sources", lambda: bool(project_manager.sources))
    targets.register_condition("project.has_highlights", project_manager.db_annotations.has_highlights)
    targets.register_condition("project.has_findings", lambda: _any(project_count(project_manager, _FINDINGS)))
    targets.register_condition_family(CAPABILITY, lambda name: _ready(capability_service, name))


def _any(found) -> bool:
    return found is not None and found.number > 0


def _ready(capability_service, capability_id: str) -> bool:
    try:
        return capability_service.available(capability_id)
    except KeyError:                # its plugin was removed
        return False
