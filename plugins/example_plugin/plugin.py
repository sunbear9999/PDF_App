"""
Example Papyrus plugin skeleton.

Drop a directory like this under plugins/<name>/plugin.py and name the
main class ``Plugin``.  It will be discovered and registered automatically
at startup.  This skeleton demonstrates the full API surface.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from core.plugins.papyrus_api import PapyrusAPI
    from core.registries import BlueprintRegistry, WorkspaceAIToolRegistry, OntologyRegistry
    from core.plugins.base_plugins import PluginDockSpec
    from core.plugins.extension_registry import PluginExtensionRegistry


class Plugin:
    plugin_id = "example_plugin"
    name = "Example Plugin"
    version = "0.1.0"
    dependencies: list = []
    requires_internet: bool = False

    def on_load(self, api: "PapyrusAPI") -> None:
        """Primary lifecycle hook — API is fully available here."""
        self._greeted = False
        api.register_help_topic({
            "id": "example_plugin.overview", "title": "The example plugin", "category": "Plugins", "level": "advanced",
            "summary": "A skeleton to copy when you write a plugin. It adds this page and a short walkthrough.",
            "body": "Its code is in `plugins/example_plugin/plugin.py`. It changes nothing in your projects.",
        })
        # A fact a step can wait for. Keep it instant: it is asked while the step is on screen.
        api.register_walkthrough_condition("example_plugin.greeted", lambda: self._greeted)
        # The same fields as the YAML files in core/help/content/walkthroughs/.
        api.register_walkthrough({
            "id": "example_plugin.tour", "title": "What a plugin can teach", "version": 1, "minutes": 1,
            "level": "advanced", "outcome": "You have seen a walkthrough that a plugin added.",
            "steps": [
                {"id": "open_notes", "title": "Open the Notes List", "target": "toolbar.other_tools_btn",
                 "text": "Choose **Notes List** in **Other Tools**. This step notices when the dock is open.",
                 "done_when": {"condition": "dock_open.notes"}},
                {"id": "read_page", "title": "Read the plugin's help page", "help": "example_plugin.overview",
                 "text": "Plugins can add help pages too. **Read more in Help** opens this plugin's page."},
            ],
        })

    def on_register(self, api: "PapyrusAPI") -> None:
        """Backward-compat alias for on_load."""
        pass

    def register_blueprints(self, registry: "BlueprintRegistry") -> None:
        pass

    def register_workspace_tools(self, registry: "WorkspaceAIToolRegistry") -> None:
        pass

    def register_ontology_types(self, registry: "OntologyRegistry") -> None:
        pass

    def get_dock_spec(self) -> "Optional[PluginDockSpec]":
        return None

    def register_gui_extensions(self, registry: "PluginExtensionRegistry") -> None:
        pass

    def on_project_open(self, filepath: str) -> None:
        pass

    def on_project_close(self) -> None:
        pass

    def on_unload(self) -> None:
        pass
