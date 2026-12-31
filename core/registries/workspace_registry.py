from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional

from core.engine.action_model import AIActionBlueprint
from core.engine.default_blueprints import DefaultBlueprints
from core.events.event_bus import EventBus
from core.events.domains.workspace_events import WorkspaceIntent, WorkspacePayload


@dataclass
class WorkspaceActionDefinition:
    id: str
    label: str
    intent_name: WorkspaceIntent
    payload_factory: Callable[..., WorkspacePayload] = field(default_factory=lambda: (lambda *args, **kwargs: WorkspacePayload()))
    contexts: List[str] = field(default_factory=list)
    shortcut: Optional[str] = None
    enabled_predicate: Optional[Callable] = None
    icon: str = ""                       # icon name (gui/icons) or an emoji

    def execute(self, *args, **kwargs):
        bus = EventBus.get_instance()
        payload = self.payload_factory(*args, **kwargs)
        if isinstance(payload, dict):
            payload = WorkspacePayload(**payload)
        bus.workspace_action_requested.emit(self.intent_name, payload)

    def is_enabled(self, context=None) -> bool:
        if not self.enabled_predicate:
            return True
        try:
            return bool(self.enabled_predicate(context))
        except Exception:
            return False


class WorkspaceActionRegistry:
    def __init__(self):
        self._actions: Dict[str, WorkspaceActionDefinition] = {}

    def register(self, definition: WorkspaceActionDefinition):
        self._actions[definition.id] = definition

    def get(self, action_id: str) -> Optional[WorkspaceActionDefinition]:
        return self._actions.get(action_id)

    def iter_context(self, context: str) -> Iterable[WorkspaceActionDefinition]:
        for action in self._actions.values():
            if context in action.contexts:
                yield action


@dataclass
class WorkspaceNodeTypeDefinition:
    id: str
    label: str
    description: str
    base_type_id: Optional[str] = None
    action_ids: List[str] = field(default_factory=list)
    display_factory: Optional[Callable] = None
    plugin_id: Optional[str] = None
    entity_types: List[str] = field(default_factory=list)  # ontology types this display serves

    def inherits_from(self, type_id: str) -> bool:
        return self.id == type_id or self.base_type_id == type_id

    def build_display_text(self, node, expanded: bool = False) -> str:
        if self.display_factory:
            return self.display_factory(node, expanded)
        return getattr(node, "note", "") or getattr(node, "quote", "") or ""


class WorkspaceNodeTypeRegistry:
    def __init__(self):
        self._types: Dict[str, WorkspaceNodeTypeDefinition] = {}

    def register(self, definition: WorkspaceNodeTypeDefinition):
        self._types[definition.id] = definition

    def get(self, type_id: str) -> Optional[WorkspaceNodeTypeDefinition]:
        return self._types.get(type_id)

    def all(self) -> Iterable[WorkspaceNodeTypeDefinition]:
        return self._types.values()

    def remove_by_plugin(self, plugin_id: str) -> None:
        self._types = {k: v for k, v in self._types.items()
                       if getattr(v, "plugin_id", None) != plugin_id}

    def for_entity_type(self, entity_type: str, *, has_source: bool = False, requires_source: bool = False) -> str:
        """The display type for an ontology type: an explicit claim first, then source-backed quote, then text."""
        for definition in self._types.values():
            if entity_type in definition.entity_types:
                return definition.id
        if has_source and requires_source and "workspace.node.quote" in self._types:
            return "workspace.node.quote"
        return "workspace.node.text"

    def resolve(self, node) -> WorkspaceNodeTypeDefinition:
        type_id = getattr(node, "node_type_id", None) or infer_workspace_node_type_id(node)
        return self.get(type_id) or self.get("workspace.node.text") or WorkspaceNodeTypeDefinition(
            id="workspace.node.text",
            label="Text Node",
            description="Basic workspace text node.",
            action_ids=["node.edit", "node.color", "node.font_size", "node.connect"],
        )


def infer_workspace_node_type_id(node) -> str:
    is_custom = bool(getattr(node, "is_custom", False))
    has_source = bool(getattr(node, "pdf_path", None) or getattr(node, "highlight_id", None) or getattr(node, "quote", ""))
    return "workspace.node.quote" if has_source and not is_custom else "workspace.node.text"


def build_text_node_display(node, expanded: bool = False) -> str:
    return getattr(node, "note", "") or ""


def build_quote_node_display(node, expanded: bool = False) -> str:
    note = getattr(node, "note", "") or ""
    quote = getattr(node, "quote", "") or ""
    if note and quote and quote != note:
        return f'{note}\n\n"{quote}"'
    if note:
        return note
    return f'"{quote}"' if quote else ""


def build_data_node_display(node, expanded: bool = False) -> str:
    props = getattr(node, "entity_properties", {}) or {}
    dock = props.get("data_dock") or {}
    snapshot = dock.get("snapshot") or dock.get("grid") or {}
    title = props.get("title") or snapshot.get("name") or "Dataset"
    headers = list(snapshot.get("headers") or [])
    rows = list(snapshot.get("rows") or [])
    if not headers:
        return title
    preview_rows = rows[:8 if expanded else 3]
    lines = [title, " | ".join(str(h) for h in headers[:6])]
    lines.append(" | ".join("---" for _ in headers[:6]))
    for row in preview_rows:
        lines.append(" | ".join(str((row + [''] * len(headers))[i]) for i in range(min(len(headers), 6))))
    if len(rows) > len(preview_rows):
        lines.append(f"... {len(rows) - len(preview_rows)} more rows")
    return "\n".join(lines)


def build_chart_node_display(node, expanded: bool = False) -> str:
    props = getattr(node, "entity_properties", {}) or {}
    dock = props.get("data_dock") or {}
    config = dock.get("chart_config") or {}
    title = props.get("title") or config.get("name") or "Chart"
    chart_type = str(config.get("chart_type") or "bar").title()
    x_field = config.get("x_field") or ""
    y_field = config.get("y_field") or ""
    lines = [title, f"{chart_type} chart"]
    if x_field or y_field:
        lines.append(f"{x_field} -> {y_field}".strip())
    return "\n".join(lines)


def build_default_workspace_node_type_registry() -> WorkspaceNodeTypeRegistry:
    registry = WorkspaceNodeTypeRegistry()
    base_actions = ["node.edit", "node.color", "node.font_size", "node.connect"]
    registry.register(WorkspaceNodeTypeDefinition(
        id="workspace.node.text",
        label="Text Node",
        description="A basic workspace idea or note node.",
        action_ids=base_actions,
        display_factory=build_text_node_display,
    ))
    registry.register(WorkspaceNodeTypeDefinition(
        id="workspace.node.quote",
        label="Quote Node",
        description="A source-backed quote/evidence node with PDF navigation.",
        base_type_id="workspace.node.text",
        action_ids=[*base_actions, "node.jump", "node.copy_citation"],
        entity_types=["entity.quote", "entity.evidence"],
        display_factory=build_quote_node_display,
    ))
    registry.register(WorkspaceNodeTypeDefinition(
        id="workspace.node.data",
        label="Data Node",
        description="A structured dataset captured from the Data Dock.",
        base_type_id="workspace.node.text",
        action_ids=base_actions,
        entity_types=["entity.data_table"],
        display_factory=build_data_node_display,
    ))
    registry.register(WorkspaceNodeTypeDefinition(
        id="workspace.node.chart",
        label="Chart Node",
        description="A chart generated from a Data Dock dataset, or captured from a source.",
        base_type_id="workspace.node.text",
        action_ids=[*base_actions, "node.jump"],
        entity_types=["entity.chart"],
        display_factory=build_chart_node_display,
    ))
    registry.register(WorkspaceNodeTypeDefinition(
        id="workspace.node.language", label="Language", description="A source-backed language or dialect.",
        base_type_id="workspace.node.quote", action_ids=[*base_actions, "node.jump", "node.copy_citation"],
        entity_types=["entity.language"],
        display_factory=build_quote_node_display,
    ))
    return registry


@dataclass
class WorkspaceAIToolDefinition:
    id: str
    label: str
    description: str
    blueprint_key: str
    fallback_factory: Callable[..., AIActionBlueprint]
    requires_selection: bool = True
    mount_points: List[str] = field(default_factory=lambda: ["workspace_toolbar", "workspace_context_menu"])
    workspace_filters: Optional[List[str]] = None
    review_before_apply: bool = True
    # How the GUI shows the result: "text" (read and copy), "issues" (rows with Focus),
    # "groups" (suggestions the user approves before anything is added).
    result_kind: str = "text"
    icon: str = ""                       # icon name (gui/icons) or an emoji

    def resolve_filters(self, blueprint: AIActionBlueprint) -> List[str]:
        if self.workspace_filters is not None:
            return list(self.workspace_filters)
        if blueprint.steps:
            return list(getattr(blueprint.steps[0], "permissions", []) or ["all"])
        return ["all"]


class WorkspaceAIToolRegistry:
    def __init__(self):
        self._tools: Dict[str, WorkspaceAIToolDefinition] = {}

    def register(self, definition: WorkspaceAIToolDefinition):
        self._tools[definition.id] = definition

    def get(self, tool_id: str) -> Optional[WorkspaceAIToolDefinition]:
        return self._tools.get(tool_id)

    def iter_mount(self, mount_point: str) -> Iterable[WorkspaceAIToolDefinition]:
        for tool in self._tools.values():
            if mount_point in tool.mount_points:
                yield tool

    def remove_by_plugin(self, plugin_id: str) -> None:
        self._tools = {k: v for k, v in self._tools.items()
                       if getattr(v, "plugin_id", None) != plugin_id}


def build_default_workspace_ai_tool_registry() -> WorkspaceAIToolRegistry:
    registry = WorkspaceAIToolRegistry()
    # Generative tools only where a draft or a second opinion helps; each one says so, uses the
    # Main Answer model role, and changes the board only after the user approves (Group).
    defaults = [
        WorkspaceAIToolDefinition(
            id="workspace.ai.outline",
            label="Draft Outline (generative AI)",
            icon="note",
            description="A local language model drafts a paper outline from the selected cards (or the whole "
                        "board), citing the cards each point comes from. A draft to edit, not a finished plan.",
            blueprint_key="Generate Workspace Outline",
            fallback_factory=DefaultBlueprints.get_workspace_outline_blueprint,
            requires_selection=False,
            workspace_filters=["text", "edges", "doc_meta", "argument"],
            result_kind="text",
        ),
        WorkspaceAIToolDefinition(
            id="workspace.ai.weakpoints",
            label="Find Weakpoints (generative AI)",
            icon="search",
            description="A local language model reviews the selected cards (or the whole board) and lists up to six "
                        "specific weak spots, each with the cards involved and one next step. Check each one yourself.",
            blueprint_key="Identify Workspace Weakpoints",
            fallback_factory=DefaultBlueprints.get_workspace_weakpoints_blueprint,
            requires_selection=False,
            workspace_filters=["text", "edges", "doc_meta", "argument"],
            result_kind="issues",
        ),
        WorkspaceAIToolDefinition(
            id="workspace.ai.group",
            label="Suggest Groups (generative AI)",
            icon="folder_open",
            description="A local language model suggests themes that group the selected cards. Nothing changes until "
                        "you approve a suggestion; approved groups get a label card linked with Part Of.",
            blueprint_key="Group Selected Nodes",
            fallback_factory=DefaultBlueprints.get_workspace_group_blueprint,
            requires_selection=True,
            workspace_filters=["text", "argument"],
            result_kind="groups",
        ),
    ]
    for definition in defaults:
        registry.register(definition)
    return registry


def build_default_workspace_action_registry() -> WorkspaceActionRegistry:
    registry = WorkspaceActionRegistry()

    actions_setup = [
        ("workspace.add_board", "add", "Board", WorkspaceIntent.BOARD_ADD, lambda: WorkspacePayload(), ["toolbar"], None),
        ("workspace.export", "camera", "Export", WorkspaceIntent.WORKSPACE_EXPORT, lambda: WorkspacePayload(), ["toolbar", "canvas"], None),
        ("workspace.reset_filters", "warning", "Clear", WorkspaceIntent.FILTERS_RESET, lambda: WorkspacePayload(), ["toolbar"], "Ctrl+W"),
        ("workspace.recenter", "select_target", "Center", WorkspaceIntent.VIEW_RECENTER, lambda: WorkspacePayload(), ["toolbar"], None),
        ("workspace.undo", "undo", "Undo", WorkspaceIntent.UNDO_TRIGGERED, lambda: WorkspacePayload(), ["toolbar"], "Ctrl+Z"),
        ("workspace.redo", "redo", "Redo", WorkspaceIntent.REDO_TRIGGERED, lambda: WorkspacePayload(), ["toolbar"], "Ctrl+Y"),
        ("workspace.declutter", "clean", "Declutter", WorkspaceIntent.DECLUTTER_TRIGGERED, lambda node=None: WorkspacePayload(target=node.node_id if node else None), ["toolbar", "canvas", "selection", "node"], "Ctrl+D"),

        ("node.edit", "edit", "Edit Note Text", WorkspaceIntent.NODE_EDIT_START, lambda node: WorkspacePayload(node_id=node.node_id), ["node"], None),
        ("node.color", "palette", "Change Color", WorkspaceIntent.NODE_COLOR_REQUEST, lambda node: WorkspacePayload(node_ids=[node.node_id]), ["node"], None),
        ("node.font_size", "measure", "Change Font Size", WorkspaceIntent.NODE_FONT_REQUEST, lambda node: WorkspacePayload(node_id=node.node_id), ["node"], None),
        ("node.verify", "warning", "Mark as Verified", WorkspaceIntent.NODE_VERIFY_TOGGLE, lambda node: WorkspacePayload(node_id=node.node_id), ["node"], None),
        ("node.jump", "location", "Jump to Source", WorkspaceIntent.NODE_JUMP_REQUEST, lambda node: WorkspacePayload(node_id=node.node_id), ["node"], None),
        ("node.connect", "link", "Connect", WorkspaceIntent.NODE_CONNECT_START, lambda node: WorkspacePayload(node_id=node.node_id), ["node"], None),
        ("node.manage_tags", "tag", "Manage Tags", WorkspaceIntent.NODE_TAGS_MANAGE, lambda node: WorkspacePayload(node_ids=[node.node_id]), ["node"], None),
        ("node.copy_citation", "clipboard", "Copy In-Text Citation", WorkspaceIntent.NODE_CITATION_COPY, lambda node: WorkspacePayload(node_id=node.node_id), ["node"], None),

        ("edge.edit", "edit", "Edit Connection Text", WorkspaceIntent.EDGE_EDIT_START, lambda edge: WorkspacePayload(edge_id=edge.edge_id), ["edge"], None),
        ("edge.color", "palette", "Change Line Color", WorkspaceIntent.EDGE_COLOR_REQUEST, lambda edge: WorkspacePayload(edge_id=edge.edge_id), ["edge"], None),
        ("edge.weight", "measure", "Change Line Weight", WorkspaceIntent.EDGE_WEIGHT_REQUEST, lambda edge: WorkspacePayload(edge_id=edge.edge_id), ["edge"], None),
        ("edge.delete", "delete", "Delete Connection", WorkspaceIntent.EDGE_DELETE_REQUEST, lambda edge: WorkspacePayload(edge_id=edge.edge_id), ["edge"], None),

        ("selection.delete", "delete", "Remove Selected", WorkspaceIntent.SELECTION_DELETE, lambda: WorkspacePayload(), ["selection"], None),
        ("selection.color", "palette", "Change Selected Color", WorkspaceIntent.SELECTION_COLOR_REQUEST, lambda: WorkspacePayload(), ["selection"], None),
        ("selection.manage_tags", "tag", "Manage Selected Tags", WorkspaceIntent.SELECTION_TAGS_MANAGE, lambda: WorkspacePayload(), ["selection"], None),
    ]

    for action_id, icon, label, intent, p_factory, contexts, shortcut in actions_setup:
        registry.register(WorkspaceActionDefinition(action_id, label, intent, p_factory, contexts, shortcut, icon=icon))

    return registry
