"""Shared declaration for application and plugin actions."""

from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass
class ActionSpec:
    """
    A single, mount-point-aware action that can appear in multiple GUI locations.

    Plugins register these via api.gui_extensions.add_action(spec) or
    directly into the ActionRegistry on AppContext.
    """
    action_id: str
    label: str
    icon: str = ""
    tooltip: str = ""
    callback: Optional[Callable] = None
    shortcut: str = ""
    enabled_predicate: Optional[Callable[[], bool]] = None

    # Where this action appears. See module docstring for valid values.
    mounts: list[str] = field(default_factory=list)

    # Controls ordering within a mount point (lower = earlier).
    priority: int = 50
    separator_before: bool = False

    # Plugin ownership for hot-reload cleanup.
    plugin_id: str = ""

    # Future: if set, callback is derived from running this blueprint.
    blueprint_id: str = ""

    # Optional contract for actions also callable with a parameter mapping.
    parameter_schema: dict = field(default_factory=dict)

