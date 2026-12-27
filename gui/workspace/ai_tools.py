"""Generative workspace tools: the 🤖 menu, result review and applying approved groups.

Three tools are registered (``workspace_ai_tools_registry``): Draft Outline, Find Weakpoints
and Suggest Groups. Each runs a registered blueprint through the Master Runner
(``WorkspaceAIService.enqueue_tool``), is labelled as generative AI, and returns its output
here through ``WorkspaceAIService.tool_result``. Output is checked by
``core/services/knowledge/workspace_ai_results.py`` and shown for review: outlines and weak
spots are read-only; group suggestions change the board only for the ones the user
approves, as one undo step, with ``entity_state.ai_generated`` set on the new label cards.
"""
from __future__ import annotations

import uuid

from PySide6.QtCore import QObject, QPointF

from core.models.ontology_model import EntityType as E
from core.models.ontology_model import RelationType as R
from core.registries import release_availability as release
from core.services.knowledge import workspace_ai_results as results
from gui.components.capability_gate import gate_menu_action
from gui.icons import with_spec
from gui.utils.window_fit import fit_to_screen

GROUP_GAP = 150
LABEL_W, LABEL_H = 220, 70
GROUP_COLOR = "#5b4a7a"


def _notify(text: str, level: str = "info") -> None:
    try:
        from core.services.notifications import notify
        notify(text, level, key="workspace.ai_tools")
    except Exception:
        pass


class WorkspaceAITools(QObject):
    def __init__(self, view):
        super().__init__(view if isinstance(view, QObject) else None)
        self.view = view
        self.dialog = None
        service = getattr(view._ctx, "workspace_ai_service", None)
        if service is not None and hasattr(service, "tool_result"):
            service.tool_result.connect(self.show_result)
            service.tool_started.connect(self._started)

    @classmethod
    def for_view(cls, view) -> "WorkspaceAITools":
        tools = getattr(view, "_ai_tools", None)
        if tools is None:
            tools = view._ai_tools = cls(view)
        return tools

    def _registry(self):
        return getattr(self.view._ctx, "workspace_ai_tools_registry", None)

    def _started(self, tool_id: str) -> None:
        tool = self._registry().get(tool_id) if self._registry() else None
        _notify(f"{tool.label if tool else 'AI tool'}: the local model is working. The result opens here.")

    # -- results --------------------------------------------------------------------
    def titles(self, id_map) -> dict:
        from gui.workspace.section_outline import card_text
        return {real: results.short_title(card_text(self.view.nodes[real]))
                for real in id_map.values() if real in self.view.nodes}

    def show_result(self, tool_id: str, raw, id_map) -> None:
        registry = self._registry()
        tool = registry.get(tool_id) if registry else None
        if tool is None:
            return
        kind, payload = tool.result_kind, None
        if kind == "issues":
            payload = results.parse_weakpoints(raw, id_map)
        elif kind == "groups":
            payload = results.parse_groups(raw, id_map)
        if payload is None:          # not the expected structure (e.g. an older saved blueprint)
            kind, payload = "text", str(raw if not isinstance(raw, (dict, list)) else raw)
        if kind == "text":
            payload = results.cite_cards(str(payload), id_map, self.titles(id_map))
        from gui.components.dialogs.workspace_ai_results_dialog import WorkspaceAIResultsDialog
        if self.dialog is not None:
            self.dialog.close()
        self.dialog = WorkspaceAIResultsDialog(self, tool, kind, payload, self.titles(id_map), self.view)
        self.dialog.destroyed.connect(lambda *_: setattr(self, "dialog", None))
        fit_to_screen(self.dialog).show()

    def focus(self, node_ids) -> int:
        nodes = [self.view.nodes[n] for n in node_ids if n in self.view.nodes]
        if not nodes:
            return 0
        self.view.scene_obj.clearSelection()
        for node in nodes:
            node.setSelected(True)
        self.view.centerOn(nodes[0])
        return len(nodes)

    # -- applying approved groups ----------------------------------------------------
    def apply_groups(self, groups) -> int:
        """Add a label card per approved group and link its cards with Part Of; one undo step."""
        groups = [g for g in groups if sum(n in self.view.nodes for n in g["node_ids"]) >= 2]
        if not groups:
            return 0
        view = self.view
        view.save_state_for_undo()
        for group in groups:
            self._add_group(group)
        view._refresh_graph_annotations()
        view._mark_workspace_dirty(autosave=True)
        _notify(f"Added {len(groups)} group(s). Undo removes them.")
        return len(groups)

    def _add_group(self, group):
        from gui.workspace.workspace_items import Edge, Node
        view = self.view
        members = [view.nodes[n] for n in group["node_ids"] if n in view.nodes]
        registry = getattr(view._ctx, "ontology_registry", None)
        blueprint = registry.get_entity_blueprint(E.CONCEPT.value)
        props = blueprint.build_default_properties({"text": group["label"], "title": group["label"],
                                                    "description": group.get("reason", "")})
        state = {"ai_generated": True, "is_verified": False, "origin": "ai_group_suggestion"}
        node = Node(f"group:{uuid.uuid4()}", "", group["label"], GROUP_COLOR, width=LABEL_W, height=LABEL_H,
                    node_type_id=view.workspace_node_types.for_entity_type(E.CONCEPT.value),
                    entity_type=blueprint.type_key, entity_properties=props, entity_state=state,
                    node_type_registry=view.workspace_node_types, ontology_registry=registry,
                    action_registry=getattr(view, "workspace_actions", None))
        view.scene_obj.addItem(node)
        left = min(m.pos().x() for m in members)
        right = max(m.pos().x() + m.rect().width() for m in members)
        top = min(m.pos().y() for m in members)
        node.setPos(QPointF((left + right - LABEL_W) / 2, top - GROUP_GAP))
        view.nodes[node.node_id] = node
        relation = R.PART_OF.value
        if not registry.validate_relation(relation, members[0].entity_type or "", node.entity_type):
            relation = R.BASIC.value
        relation_blueprint = registry.get_relation_blueprint(relation)
        for member in members:
            edge = Edge(member, node, "part of", str(uuid.uuid4()), relation_type=relation, weight=1,
                        relation_properties=relation_blueprint.build_default_properties({"label": "part of"}),
                        relation_state={"origin": "ai_group_suggestion", "ai_generated": True})
            view.scene_obj.addItem(edge)
            view.edges.append(edge)
        node.refresh_layout()
        return node


def build_menu(view, parent_widget):
    """The 🤖 menu: the registered generative tools, each saying what it sends and returns."""
    from PySide6.QtWidgets import QMenu
    from core.events.domains.workspace_events import WorkspaceEvent, WorkspaceEventPayload
    menu = QMenu(release.label(release.BOARD_AI, "Generative AI tools"), parent_widget)
    menu.setToolTipsVisible(True)
    WorkspaceAITools.for_view(view)
    registry = getattr(view._ctx, "workspace_ai_tools_registry", None)
    if registry is None:
        return menu
    header = menu.addAction(release.label(release.BOARD_AI, "Generative AI tools") + ": check every result.")
    header.setEnabled(False)
    menu.addSeparator()
    bus = getattr(view._ctx, "bus", None) or getattr(view, "bus", None)
    for tool in registry.iter_mount("workspace_context_menu"):
        action = with_spec(menu.addAction(""), tool)
        action.setToolTip(tool.description)
        action.triggered.connect(lambda _=False, t=tool.id: bus.run_ai_tool.emit(
            WorkspaceEvent.RUN_AI_TOOL, WorkspaceEventPayload(
                tool_id=t, workspace_id=view.current_workspace_id,
                selected_ids=[n.node_id for n in view._selected_nodes()])))
        gate_menu_action(menu, view._ctx, "ai.workspace_tools", action)
    return menu
