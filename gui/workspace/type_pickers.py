"""Node-type picker (with presets) and Smart connect, moved out of ``workspace_view``.

Smart connect: finishing a drag opens a small menu of connection types ranked for this pair
of node types (``core.ontology.connect_suggestions``), each written as a sentence with the
node titles ("'Quote …' supports 'Claim …'"). The edge is created with defaults at once;
details are edited later in the connection inspector. Follow-up also offers the reversed
sentence, stored canonically by swapping the endpoints.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QLabel, QMenu, QVBoxLayout

from core.models.ontology_model import RelationType
from core.ontology import connect_suggestions
from core.ontology import rollup_contract as C

TOP_CHOICES = 4
TITLE_CHARS = 28


@dataclass
class PresetChoice:
    """Looks like an EntityBlueprint to callers, with the preset's fields and colour applied."""
    blueprint: Any
    preset: Any = None

    def __getattr__(self, name):
        return getattr(self.blueprint, name)

    @property
    def preset_color(self) -> str:
        return getattr(self.preset, "color", "") or ""

    @property
    def preset_properties(self) -> Dict[str, Any]:
        return dict(getattr(self.preset, "properties", {}) or {})

    def build_default_properties(self, overrides=None):
        props = self.blueprint.build_default_properties(self.preset_properties)
        if self.preset_color:
            props["color"] = self.preset_color
        props.update(overrides or {})
        return props


def _registry(view):
    return getattr(getattr(view, "_ctx", None), "ontology_registry", None)


def _theme(view):
    getter = getattr(view, "_theme", None)
    manager = getter() if callable(getter) else None
    if manager is None:
        from gui.theme.theme import ThemeManager
        manager = ThemeManager()
    return manager.get_theme()


def entity_choices(registry, *, require_source=False, suggested_types=()) -> List[Tuple[str, PresetChoice]]:
    suggested = set(suggested_types or ())
    blueprints = [bp for bp in registry.pickable_entities()
                  if bp.type_key != "entity.source" and (require_source or not getattr(bp, "requires_source", False))]
    blueprints.sort(key=lambda bp: (0 if bp.type_key in suggested else 1, bp.display_name))
    by_type = {bp.type_key: bp for bp in blueprints}
    rows = []
    for bp in blueprints:
        rows.append((bp.display_name, PresetChoice(bp)))
        for preset in registry.all_presets():
            if preset.entity_type == bp.type_key:
                rows.append((f"   {preset.label} ({bp.display_name} preset)", PresetChoice(by_type[bp.type_key], preset)))
    return rows


def choose_entity(view, require_source=False, current_type=None, suggested_types=None) -> Optional[PresetChoice]:
    registry = _registry(view)
    if not registry:
        return None
    rows = entity_choices(registry, require_source=require_source, suggested_types=suggested_types)
    if not rows:
        return None
    from gui.managers.dialog_manager import exec_as_modal
    from gui.utils.dialog_helpers import style_dialog_with_theme
    dialog = QDialog(view)
    dialog.setWindowTitle("Node Type")
    dialog.setMinimumWidth(420)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("Choose node type:"))
    combo = QComboBox(dialog)
    for index, (label, choice) in enumerate(rows):
        combo.addItem(label, index)
        combo.setItemData(index, choice.preset.help if choice.preset else (choice.help or choice.description), 3)  # ToolTipRole
    current = next((i for i, (_l, c) in enumerate(rows) if c.preset is None and c.type_key == current_type), 0)
    combo.setCurrentIndex(current)
    layout.addWidget(combo)
    hint = QLabel(rows[current][1].help or rows[current][1].description, dialog)
    hint.setWordWrap(True)
    combo.currentIndexChanged.connect(lambda i: hint.setText(rows[i][1].preset.help if rows[i][1].preset else (rows[i][1].help or rows[i][1].description)))
    layout.addWidget(hint)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dialog)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    style_dialog_with_theme(dialog, _theme(view))
    if exec_as_modal(dialog) != QDialog.DialogCode.Accepted:
        return None
    return rows[combo.currentData()][1]


def node_title(node) -> str:
    props = getattr(node, "entity_properties", {}) or {}
    text = (props.get("title") or getattr(node, "note", "") or getattr(node, "quote", "") or props.get("text") or "").strip()
    text = " ".join(text.split())
    return "‘" + (text if len(text) <= TITLE_CHARS else text[:TITLE_CHARS - 1] + "…") + "’"


def connection_options(registry, source_node, target_node) -> List[Tuple[str, Any, bool]]:
    """(sentence, blueprint, reversed) rows, best first. ``reversed`` swaps the endpoints."""
    source_type = getattr(source_node, "entity_type", "entity.text")
    target_type = getattr(target_node, "entity_type", "entity.text")
    a, b = node_title(source_node), node_title(target_node)
    rows = []
    for key in connect_suggestions.suggest(registry, source_type, target_type):
        blueprint = registry.get_relation_blueprint(key)
        rows.append((connect_suggestions.sentence(blueprint, a, b), blueprint, False))
        if key == RelationType.FOLLOW_UP.value:
            rows.append((connect_suggestions.sentence(blueprint, b, a), blueprint, True))
    return rows


def pick_from_menu(view, rows) -> Optional[Tuple[Any, bool]]:
    """Show the ranked menu at the cursor; returns (blueprint, reversed) or None."""
    menu = QMenu(view)
    header = menu.addAction("Connect as…")
    header.setEnabled(False)
    chosen = {}
    groups: Dict[str, QMenu] = {}
    for index, (text, blueprint, reverse) in enumerate(rows):
        if index < TOP_CHOICES:
            target_menu = menu
        else:
            if "more" not in groups:
                menu.addSeparator()
                groups["more"] = menu.addMenu("More connection types")
            group = blueprint.group or "Other"
            if group not in groups:
                groups[group] = groups["more"].addMenu(group)
            target_menu = groups[group]
        action = target_menu.addAction(text)
        action.setToolTip(blueprint.help or blueprint.description)
        chosen[action] = (blueprint, reverse)
    menu.setToolTipsVisible(True)
    picked = menu.exec(QCursor.pos())
    return chosen.get(picked)


def finish_connection(view, target_node):
    """Replace of ``WorkspaceView.finish_connection``: ranked menu, then one edge with defaults."""
    from gui.workspace.workspace_items import Edge
    from core.utils.workspace_utils import edge_model_from_edge
    source_node, registry = view.connecting_node, _registry(view)
    if source_node is None or registry is None or target_node is None or target_node is source_node:
        view._finish_connection_cleanup()
        return None
    rows = connection_options(registry, source_node, target_node)
    if not rows:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(view, "No Valid Connection", "No connection type can link these two kinds of node.")
        view._finish_connection_cleanup()
        return None
    picked = pick_from_menu(view, rows)
    if not picked:
        view._finish_connection_cleanup()
        return None
    relation, reverse = picked
    start, end = (target_node, source_node) if reverse else (source_node, target_node)
    props = relation.build_default_properties()
    if relation.type_key == RelationType.FOLLOW_UP.value:
        props["relation_direction"] = C.DIRECTION_SOURCE_FOLLOWS
        if reverse:
            props["orientation_canonicalized"] = True
    view.save_state_for_undo()
    edge = Edge(start, end, props.get("label") or relation.display_name, relation_type=relation.type_key,
                relation_properties=props, relation_state=relation.build_default_state({"origin": "workspace"}))
    view.scene_obj.addItem(edge)
    view.edges.append(edge)
    view._emit_edge_added(edge_model_from_edge(edge))
    view._refresh_graph_annotations()
    view._mark_workspace_dirty(autosave=True)
    view._finish_connection_cleanup()
    _open_details(view, edge, registry)
    return edge


def _open_details(view, edge, registry) -> bool:
    """Settings → Workspace "Open connection details": fill in strength, notes… right away.
    Part of the same undo step as creating the connection; cancelling keeps the defaults."""
    from core.services.knowledge.workspace_preferences import preferences
    prefs = preferences(getattr(view, "_ctx", None))
    if prefs is None or not prefs.get("open_connection_details"):
        return False
    from gui.workspace.connection_editor import edit_connection
    theme_manager = view._theme() if hasattr(view, "_theme") else None
    return edit_connection(view, edge, registry, theme_manager.get_theme() if theme_manager else None, checkpoint=False)
