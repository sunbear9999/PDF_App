"""
core/plugins/extension_registry.py

Collects all GUI extension specs contributed by plugins.
Plugins call api.gui_extensions.add_*() in register_gui_extensions().
The GUI layer reads these specs at startup to wire up toolbar buttons,
docks, research tabs, menu items, shortcuts, commands, and workspace
context-menu items.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass
class ThemeSpec:
    """A theme contributed by a plugin. Not persisted across sessions."""
    name: str
    theme_dict: Dict[str, str]
    plugin_id: str = ""


@dataclass
class ToolbarButtonSpec:
    """A button to inject into a named dock's toolbar."""
    button_id: str
    label: str
    tooltip: str = ""
    icon: str = ""
    callback: Optional[Callable] = None
    dock_target: str = ""   # e.g. "research", "citations"
    position: int = 50
    plugin_id: str = ""


@dataclass
class ResearchTabSpec:
    """A tab to inject into the Research Assistant dock."""
    tab_id: str
    label: str
    factory: Optional[Callable] = None   # factory(app_context) -> QWidget
    target_id: str = ""                  # AI output router target id
    icon: str = ""                       # short icon/text for sidebar nav button (emoji or 1-3 chars)
    position: int = 50
    plugin_id: str = ""


@dataclass
class AIOutputRendererSpec:
    """A custom widget factory for a named AI output payload type."""
    payload_type: str
    factory: Optional[Callable] = None
    plugin_id: str = ""


@dataclass
class AIWidgetSpec:
    """
    Full widget registration: backend definition + optional GUI renderer.

    Plugins use api.widgets.register(AIWidgetSpec(...)) in on_load().
    This bundles the AIWidgetDefinition (prompt, parser, metadata) with an
    optional renderer_factory so a single call wires everything end-to-end.

    Example::

        from core.registries.ai_widget_registry import AIWidgetDefinition
        from core.plugins.extension_registry import AIWidgetSpec

        api.widgets.register(AIWidgetSpec(
            definition=AIWidgetDefinition(
                widget_id="my_timeline",
                label="Timeline",
                prompt_key="My Timeline Format",
                default_prompt="Output a JSON array of {date, event, description} objects...",
                payload_parser=_parse_timeline,
                plugin_id=plugin_id,
            ),
            renderer_factory=lambda payload, parent: TimelineWidget(payload, parent),
        ))
    """
    definition: Any  # AIWidgetDefinition — typed as Any to avoid circular import
    renderer_factory: Optional[Callable] = None
    # convenience: forward the plugin_id from definition.plugin_id if not overridden
    plugin_id: str = ""

    def __post_init__(self):
        if not self.plugin_id and self.definition is not None:
            self.plugin_id = getattr(self.definition, "plugin_id", "") or ""


@dataclass
class CitationSourceHandlerSpec:
    """
    Jump-to-source navigation handler for a source_type.

    Originally citation-only; this is now the single source_type-keyed
    dispatch point for all "jump to source" navigation (citations, notes,
    highlights, RAG hits) — see SourceViewerHost.jump_to_source.
    """
    source_type: str
    callback: Callable[[dict, Any], None]  # callback(locator: dict, app_context)
    plugin_id: str = ""


@dataclass
class SourceViewerSpec:
    """
    GUI viewer widget factory for a source_type.

    Registered by core (for built-in formats, from gui/main_window.py — never
    from core/, since papyrus_core.py must not import gui) or by a plugin via
    api.gui_extensions.add_source_viewer(). SourceViewerHost builds one widget
    per registered spec and dispatches to it by source_type.
    """
    source_type: str
    viewer_factory: Callable[[Any, Any], Any]   # factory(app_context, parent) -> QWidget
    display_name: str = ""
    plugin_id: str = ""


@dataclass
class DockSpec:
    """A standalone dock window contributed by a plugin."""
    id: str
    label: str
    menu_name: str = ""
    factory: Optional[Callable] = None   # factory(app_context) -> QWidget
    area: str = "right"
    closable: bool = True
    is_singleton: bool = True            # True = at most one instance; False = multi-spawnable
    plugin_id: str = ""
    icon: str = ""                       # icon name (docs: gui/icons/registry.py) or an emoji


@dataclass
class MenuItemSpec:
    """A menu item to inject into a named application menu."""
    item_id: str
    menu_name: str           # "File" | "Edit" | "View" | "Tools" | "Plugins" | custom
    label: str
    callback: Optional[Callable] = None
    shortcut: str = ""
    icon: str = ""
    separator_before: bool = False
    position: int = 999
    plugin_id: str = ""


@dataclass
class MainToolbarButtonSpec:
    """A button to inject into the main application toolbar."""
    button_id: str
    label: str
    tooltip: str = ""
    icon: str = ""
    callback: Optional[Callable] = None
    position: str = "right"   # "left" | "center" | "right"
    priority: int = 50
    plugin_id: str = ""


@dataclass
class ShortcutSpec:
    """A global keyboard shortcut registered with the main window."""
    shortcut_id: str
    key_sequence: str         # e.g. "Ctrl+Shift+Z"
    label: str
    callback: Optional[Callable] = None
    plugin_id: str = ""


@dataclass
class CommandSpec:
    """A command palette entry (Ctrl+P)."""
    command_id: str
    label: str
    description: str = ""
    callback: Optional[Callable] = None
    shortcut: str = ""
    category: str = "Plugin"
    plugin_id: str = ""


@dataclass
class WorkspaceContextMenuSpec:
    """An item to inject into workspace canvas/node context menus."""
    item_id: str
    label: str
    callback: Optional[Callable] = None   # receives WorkspaceContextMenuContext
    icon: str = ""
    context: str = "always"   # "node" | "edge" | "canvas" | "selection" | "always"
    plugin_id: str = ""


@dataclass
class WorkspaceContextMenuContext:
    """Passed to WorkspaceContextMenuSpec.callback when triggered."""
    node_ids: List[str]
    edge_ids: List[str]
    workspace_id: int
    event_bus: Any


@dataclass
class DockActionContext:
    """Passed to DockActionSpec.callback or used to build initial_state for a workflow."""
    dock_id: str                            # "source_viewer", "essay_dock", "data_dock", …
    zone: str                               # "context_menu:text_selection", "toolbar", …
    selection: Optional[str] = None         # highlighted / selected text
    source_path: Optional[str] = None       # active PDF / video file path
    extra: Dict[str, Any] = None            # dock-specific payload (cell coords, entity id, …)
    app_context: Any = None                 # AppContext reference

    def __post_init__(self):
        if self.extra is None:
            self.extra = {}


@dataclass
class DockActionSpec:
    """A workflow action or callback mounted at one or more dock locations.

    Plugin example::

        from core.engine.dock_mounts import SOURCE_VIEWER_TEXT_SELECTION
        from core.plugins.extension_registry import DockActionSpec, DockActionContext

        def _handle(ctx: DockActionContext):
            selected = ctx.selection or ""
            api.workflow_runner.run_blueprint(my_blueprint, {"text": selected})

        api.register_dock_action(DockActionSpec(
            action_id="myplugin.summarize_selection",
            label="Summarize Selection",
            mounts=[SOURCE_VIEWER_TEXT_SELECTION],
            callback=_handle,
        ))
    """
    action_id: str
    label: str
    tooltip: str = ""
    icon: str = ""
    # Each string is a dock_mount constant from core.engine.dock_mounts
    mounts: List[str] = None

    # Either callback OR blueprint_id — not both
    callback: Optional[Callable[["DockActionContext"], None]] = None
    blueprint_id: Optional[str] = None              # run via WorkflowRunnerService
    blueprint_factory: Optional[Callable] = None    # fallback factory if no registry id
    # Optional: receives DockActionContext, returns dict to use as workflow initial_state
    initial_state_builder: Optional[Callable[["DockActionContext"], Dict[str, Any]]] = None

    position: int = 50
    plugin_id: str = ""
    # A capability id (core/registries/capability_registry.py). While it is not met the action is
    # greyed out, says what is missing and links to AI Setup.
    capability: str = ""

    def __post_init__(self):
        if self.mounts is None:
            self.mounts = []


@dataclass
class RagSourceFilterSpec:
    """A plugin-contributed entry shown in the Global AI Settings filter dialog."""
    source_id: str          # qualified id, e.g. "my_plugin:laws"
    label: str              # display label, e.g. "⚖️ Laws & Precedent"
    description: str = ""   # tooltip / subtitle
    plugin_id: str = ""


@dataclass
class ReadingTextFilterSpec:
    """Plugin callback that can refine reading-mode page text before tokenization."""
    filter_id: str
    label: str
    callback: Optional[Callable[[List[Any]], Optional[List[Any]]]] = None
    position: int = 50
    plugin_id: str = ""


@dataclass
class ReadingTokenTransformSpec:
    """Plugin callback that can refine reading-mode tokens before display."""
    transform_id: str
    label: str
    callback: Optional[Callable[[List[Any]], Optional[List[Any]]]] = None
    position: int = 50
    plugin_id: str = ""


@dataclass
class TabContextContributorSpec:
    """
    A context contributor injected into one or more research tabs by a plugin.

    The ``factory`` receives the tab instance (a BaseTab subclass) and returns a
    ``TabContextContributor``.  A non-None ``get_widget()`` is automatically added
    to the tab's options bar.

    Example::

        from gui.docks.unified_research.components.tab_context import TabContextContributor

        class MyContributor(TabContextContributor):
            def __init__(self, tab): ...
            def get_state(self): return {"my_key": "my_value"}

        api.gui_extensions.add_tab_context_contributor(TabContextContributorSpec(
            target_ids=["chat_dock", "brainstorm_dock"],
            factory=lambda tab: MyContributor(tab),
            plugin_id="myplugin",
        ))
    """
    target_ids: List[str]          # which tab target_ids get this contributor; empty = all tabs
    factory: Callable              # factory(tab: BaseTab) -> TabContextContributor
    position: int = 50
    plugin_id: str = ""


class PluginExtensionRegistry:
    """
    Central collector for all GUI extension specs contributed by plugins.

    Plugins call api.gui_extensions.add_*() inside register_gui_extensions().
    The loader tags each new spec with plugin_id for hot-reload cleanup.
    """

    def __init__(self) -> None:
        self._toolbar_buttons: List[ToolbarButtonSpec] = []
        self._research_tabs: List[ResearchTabSpec] = []
        self._ai_renderers: List[AIOutputRendererSpec] = []
        self._citation_source_handlers: List[CitationSourceHandlerSpec] = []
        self._source_viewers: List[SourceViewerSpec] = []
        self._extra_docks: List[DockSpec] = []
        self._menu_items: List[MenuItemSpec] = []
        self._main_toolbar_buttons: List[MainToolbarButtonSpec] = []
        self._shortcuts: List[ShortcutSpec] = []
        self._commands: List[CommandSpec] = []
        self._workspace_context_menu_items: List[WorkspaceContextMenuSpec] = []
        self._actions: List[Any] = []  # ActionSpec instances from gui.registry.action_spec
        self._themes: List[ThemeSpec] = []
        self._dock_actions: List[DockActionSpec] = []
        self._tab_context_contributors: List[TabContextContributorSpec] = []
        self._rag_source_filters: List[RagSourceFilterSpec] = []
        self._reading_text_filters: List[ReadingTextFilterSpec] = []
        self._reading_token_transforms: List[ReadingTokenTransformSpec] = []

    # ----------------------------------------------------------------
    # Registration
    # ----------------------------------------------------------------

    def add_toolbar_button(self, spec: ToolbarButtonSpec) -> None:
        self._toolbar_buttons.append(spec)

    def add_research_tab(self, spec: ResearchTabSpec) -> None:
        self._research_tabs.append(spec)

    def add_ai_renderer(self, spec: AIOutputRendererSpec) -> None:
        self._ai_renderers.append(spec)

    def add_citation_source_handler(self, spec: CitationSourceHandlerSpec) -> None:
        self._citation_source_handlers = [
            current for current in self._citation_source_handlers
            if current.source_type != spec.source_type
        ]
        self._citation_source_handlers.append(spec)

    def add_source_viewer(self, spec: SourceViewerSpec) -> None:
        """Register (or replace) the viewer widget factory for a source_type."""
        self._source_viewers = [
            current for current in self._source_viewers
            if current.source_type != spec.source_type
        ]
        self._source_viewers.append(spec)

    def add_dock(self, spec: DockSpec) -> None:
        self._extra_docks.append(spec)

    def add_menu_item(self, spec: MenuItemSpec) -> None:
        self._menu_items.append(spec)

    def add_main_toolbar_button(self, spec: MainToolbarButtonSpec) -> None:
        self._main_toolbar_buttons.append(spec)

    def add_shortcut(self, spec: ShortcutSpec) -> None:
        self._shortcuts.append(spec)

    def add_command(self, spec: CommandSpec) -> None:
        self._commands.append(spec)

    def add_workspace_context_menu_item(self, spec: WorkspaceContextMenuSpec) -> None:
        self._workspace_context_menu_items.append(spec)

    def add_theme(self, spec: "ThemeSpec") -> None:
        """Register a theme contributed by a plugin."""
        self._themes.append(spec)

    def add_dock_action(self, spec: DockActionSpec) -> None:
        """Register a DockActionSpec to be injected into dock context menus / toolbars."""
        self._dock_actions.append(spec)

    def add_tab_context_contributor(self, spec: "TabContextContributorSpec") -> None:
        """Register a TabContextContributorSpec to be instantiated by matching research tabs."""
        self._tab_context_contributors.append(spec)

    def add_rag_source_filter(self, spec: "RagSourceFilterSpec") -> None:
        """Register a plugin RAG source for the Global AI Settings filter dialog."""
        self._rag_source_filters[:] = [
            s for s in self._rag_source_filters
            if not (s.source_id == spec.source_id and s.plugin_id == spec.plugin_id)
        ]
        self._rag_source_filters.append(spec)

    def add_reading_text_filter(self, spec: ReadingTextFilterSpec) -> None:
        self._reading_text_filters[:] = [
            s for s in self._reading_text_filters
            if not (s.filter_id == spec.filter_id and s.plugin_id == spec.plugin_id)
        ]
        self._reading_text_filters.append(spec)

    def add_reading_token_transform(self, spec: ReadingTokenTransformSpec) -> None:
        self._reading_token_transforms[:] = [
            s for s in self._reading_token_transforms
            if not (s.transform_id == spec.transform_id and s.plugin_id == spec.plugin_id)
        ]
        self._reading_token_transforms.append(spec)

    def get_rag_source_filters(self) -> List["RagSourceFilterSpec"]:
        return list(self._rag_source_filters)

    def add_action(self, spec: Any) -> None:
        """Register an ActionSpec (from gui.registry.action_spec) for cross-context mounting.

        Example:
            from gui.registry.action_spec import ActionSpec
            api.gui_extensions.add_action(ActionSpec(
                action_id="myplugin.add_note",
                label="Add Note",
                mounts=["context_menu:pdf:text_selection", "context_menu:document_list:item"],
                callback=my_handler,
                plugin_id="myplugin",
            ))
        """
        self._actions.append(spec)

    def get_actions(self) -> List[Any]:
        return list(self._actions)

    # ----------------------------------------------------------------
    # Retrieval
    # ----------------------------------------------------------------

    def get_toolbar_buttons(self, dock_target: str = "") -> List[ToolbarButtonSpec]:
        if dock_target:
            return [s for s in self._toolbar_buttons if s.dock_target == dock_target]
        return list(self._toolbar_buttons)

    def get_research_tabs(self) -> List[ResearchTabSpec]:
        return sorted(self._research_tabs, key=lambda s: s.position)

    def get_ai_renderers(self) -> Dict[str, AIOutputRendererSpec]:
        return {s.payload_type: s for s in self._ai_renderers}

    def get_citation_source_handler(self, source_type: str) -> Optional[CitationSourceHandlerSpec]:
        return next(
            (spec for spec in self._citation_source_handlers if spec.source_type == source_type),
            None,
        )

    def get_source_viewer(self, source_type: str) -> Optional[SourceViewerSpec]:
        return next(
            (spec for spec in self._source_viewers if spec.source_type == source_type),
            None,
        )

    def get_source_viewers(self) -> List[SourceViewerSpec]:
        return list(self._source_viewers)

    def get_extra_docks(self) -> List[DockSpec]:
        return list(self._extra_docks)

    def get_menu_items(self, menu_name: str = "") -> List[MenuItemSpec]:
        if menu_name:
            return [s for s in self._menu_items if s.menu_name == menu_name]
        return list(self._menu_items)

    def get_main_toolbar_buttons(self, position: str = "") -> List[MainToolbarButtonSpec]:
        if position:
            return [s for s in self._main_toolbar_buttons if s.position == position]
        return list(self._main_toolbar_buttons)

    def get_shortcuts(self) -> List[ShortcutSpec]:
        return list(self._shortcuts)

    def get_commands(self) -> List[CommandSpec]:
        return list(self._commands)

    def get_reading_text_filters(self) -> List[ReadingTextFilterSpec]:
        return sorted(self._reading_text_filters, key=lambda s: s.position)

    def get_reading_token_transforms(self) -> List[ReadingTokenTransformSpec]:
        return sorted(self._reading_token_transforms, key=lambda s: s.position)

    def get_workspace_context_menu_items(self, context: str = "") -> List[WorkspaceContextMenuSpec]:
        if context:
            return [s for s in self._workspace_context_menu_items
                    if s.context in (context, "always")]
        return list(self._workspace_context_menu_items)

    # ----------------------------------------------------------------
    # Hot-reload cleanup
    # ----------------------------------------------------------------

    # ----------------------------------------------------------------
    # Backward-compat aliases (old "register_*" names)
    # ----------------------------------------------------------------

    def register_research_tab(self, spec: ResearchTabSpec) -> None:
        self.add_research_tab(spec)

    def register_toolbar_button(self, spec: ToolbarButtonSpec) -> None:
        self.add_toolbar_button(spec)

    def register_dock(self, spec: DockSpec) -> None:
        self.add_dock(spec)

    def register_menu_item(self, spec: MenuItemSpec) -> None:
        self.add_menu_item(spec)

    def register_shortcut(self, spec: ShortcutSpec) -> None:
        self.add_shortcut(spec)

    def register_command(self, spec: CommandSpec) -> None:
        self.add_command(spec)

    def register_main_toolbar_button(self, spec: MainToolbarButtonSpec) -> None:
        self.add_main_toolbar_button(spec)

    def register_workspace_context_menu_item(self, spec: WorkspaceContextMenuSpec) -> None:
        self.add_workspace_context_menu_item(spec)

    def register_reading_text_filter(self, spec: ReadingTextFilterSpec) -> None:
        self.add_reading_text_filter(spec)

    def register_reading_token_transform(self, spec: ReadingTokenTransformSpec) -> None:
        self.add_reading_token_transform(spec)

    def get_themes(self) -> List["ThemeSpec"]:
        return list(self._themes)

    def get_dock_actions(self, mount: str) -> List[DockActionSpec]:
        """Return all DockActionSpecs registered for an exact mount string."""
        return sorted(
            [s for s in self._dock_actions if mount in s.mounts],
            key=lambda s: s.position,
        )

    def get_dock_actions_for_dock(self, dock_id: str) -> List[DockActionSpec]:
        """Return all DockActionSpecs whose mount strings start with dock_id."""
        return sorted(
            [s for s in self._dock_actions if any(m.startswith(dock_id + ":") for m in s.mounts)],
            key=lambda s: s.position,
        )

    def get_tab_context_contributor_specs(self, target_id: str) -> List["TabContextContributorSpec"]:
        """Return contributor specs that apply to the given tab target_id."""
        return sorted(
            [s for s in self._tab_context_contributors
             if not s.target_ids or target_id in s.target_ids],
            key=lambda s: s.position,
        )

    def _spec_list_attrs(self) -> List[str]:
        """Canonical list of all spec-list attribute names. Used by hot-reload cleanup and tagging."""
        return [
            "_toolbar_buttons", "_research_tabs", "_ai_renderers", "_citation_source_handlers",
            "_source_viewers", "_extra_docks",
            "_menu_items", "_main_toolbar_buttons", "_shortcuts", "_commands",
            "_workspace_context_menu_items", "_actions", "_themes", "_dock_actions", "_rag_source_filters",
            "_reading_text_filters", "_reading_token_transforms",
        ]

    def remove_plugin_specs(self, plugin_id: str) -> None:
        """Remove all specs contributed by plugin_id (called during hot-reload)."""
        for attr in self._spec_list_attrs():
            setattr(self, attr, [s for s in getattr(self, attr)
                                 if getattr(s, "plugin_id", None) != plugin_id])
