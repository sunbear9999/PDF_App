"""Change a workspace node's type in place, or turn a quote into a linked claim.

Both are a single undo step. Property mapping is done by the pure
``core.ontology.type_conversion.convert``; this module only handles the canvas:
display type, connections the new type cannot keep, and layout refresh.
"""
from __future__ import annotations

import uuid

import shiboken6
from PySide6.QtCore import QPointF, QTimer
from PySide6.QtWidgets import QMessageBox

from core.ontology.registry import OntologyRegistry
from core.ontology.type_conversion import VERBATIM_TYPES, convert
from core.utils.workspace_utils import edge_model_from_edge

CLAIM_TYPE = "entity.claim"
BASIC_RELATION = "relation.basic"
CLAIM_OFFSET_X = 60


def _registry(view):
    return getattr(view._ctx, "ontology_registry", None) or OntologyRegistry()


def _has_source(node) -> bool:
    return bool(getattr(node, "source_id", None) or getattr(node, "pdf_path", None)
                or getattr(node, "highlight_id", None) or getattr(node, "quote", None))


def _node_edges(view, node):
    return [edge for edge in view.edges if node in (edge.source_node, edge.dest_node)]


def _invalid_edges(view, node, new_type, registry):
    bad = []
    for edge in _node_edges(view, node):
        source_type = new_type if edge.source_node is node else edge.source_node.entity_type
        target_type = new_type if edge.dest_node is node else edge.dest_node.entity_type
        if not registry.validate_relation(edge.relation_type, source_type, target_type):
            bad.append(edge)
    return bad


def _ask_about_edges(view, bad, display_name):
    """Return 'basic', 'remove' or None (cancel)."""
    box = QMessageBox(view)
    box.setWindowTitle("Connections that no longer fit")
    box.setText(f"{len(bad)} connection(s) cannot connect a {display_name} node with their current type.")
    box.setInformativeText("Change them to a plain Connection, or remove them?")
    keep = box.addButton("Change to Connection", QMessageBox.ButtonRole.AcceptRole)
    remove = box.addButton("Remove them", QMessageBox.ButtonRole.DestructiveRole)
    box.addButton(QMessageBox.StandardButton.Cancel)
    box.exec()
    clicked = box.clickedButton()
    return "basic" if clicked is keep else "remove" if clicked is remove else None


def _demote_edge(view, edge, registry):
    basic = registry.get_relation_blueprint(BASIC_RELATION)
    old = registry.get_relation_blueprint(edge.relation_type)
    props = dict(edge.relation_properties or {})
    legacy = dict(props.get("legacy_properties") or {})
    legacy.setdefault("previous_relation_type", edge.relation_type)
    props["legacy_properties"] = legacy
    edge.relation_type = basic.type_key
    edge.relation_properties = basic.build_default_properties(props)
    if (edge.label_text or "").strip() in ("", old.display_name):
        edge.label_text = basic.display_name
        edge.text_item.setPlainText(edge.label_text)
    if hasattr(edge, "refresh_relation_delegate"):
        edge.refresh_relation_delegate()
    edge.update_position()
    view._emit_edge_updated(edge.edge_id, {"relation_type": edge.relation_type, "previous_relation_type": old.type_key,
                                           "relation_properties": dict(edge.relation_properties), "label": edge.label_text})


def apply_node_type(view, node, new_type, *, ask=_ask_about_edges) -> bool:
    """Convert ``node`` to ``new_type``. Returns False when the user cancelled."""
    registry = _registry(view)
    blueprint = registry.get_entity_blueprint(new_type)
    old_type = getattr(node, "entity_type", "entity.text") or "entity.text"
    if blueprint.type_key == old_type:
        return True
    bad = _invalid_edges(view, node, blueprint.type_key, registry)
    resolution = ask(view, bad, blueprint.display_name) if bad else "none"
    if resolution is None:
        return False
    view.save_state_for_undo()
    props, _legacy, _dropped = convert(getattr(node, "entity_properties", {}) or {}, old_type, blueprint.type_key, registry)
    if blueprint.type_key not in VERBATIM_TYPES and not (node.note or "").strip() and (node.quote or "").strip():
        node.note = node.quote
    node.entity_type = blueprint.type_key
    node.entity_properties = props
    node.entity_state = blueprint.build_default_state(dict(getattr(node, "entity_state", {}) or {}))
    node.node_type_id = view.workspace_node_types.for_entity_type(
        blueprint.type_key, has_source=_has_source(node), requires_source=bool(blueprint.requires_source))
    for edge in bad:
        if resolution == "remove":
            view.delete_edge(edge)
        else:
            _demote_edge(view, edge, registry)
    node.refresh_layout()
    view._refresh_graph_annotations()
    view._mark_workspace_dirty(autosave=True)
    view._emit_node_updated(node.node_id, {"entity_type": blueprint.type_key, "previous_entity_type": old_type,
                                           "entity_properties": dict(node.entity_properties), "note": node.note,
                                           "node_type_id": node.node_type_id})
    return True


def change_node_type(view, node):
    if not node:
        return
    blueprint = view._choose_entity_blueprint(
        require_source=_has_source(node),
        current_type=getattr(node, "entity_type", None),
        suggested_types=(getattr(node, "entity_properties", {}) or {}).get("suggested_entity_types", []),
    )
    if not blueprint:
        return
    same_type = blueprint.type_key == getattr(node, "entity_type", None)
    if apply_node_type(view, node, blueprint.type_key):
        apply_preset(view, node, blueprint, checkpoint=same_type)


def apply_preset(view, node, choice, *, checkpoint=False):
    """A preset (e.g. Counterargument) sets its role and colour on top of the type change.

    ``checkpoint`` makes it its own undo step, for when the type itself did not change.
    """
    preset = getattr(choice, "preset_properties", None)
    if not preset:
        return False
    if checkpoint:
        view.save_state_for_undo()
    node.entity_properties.update(preset)
    if getattr(choice, "preset_color", ""):
        from PySide6.QtGui import QBrush, QColor
        node.entity_properties["color"] = node.color = choice.preset_color
        node.setBrush(QBrush(QColor(node.color)))
    node.refresh_layout()
    view._mark_workspace_dirty(autosave=True)
    view._emit_node_updated(node.node_id, {"entity_properties": dict(node.entity_properties), "color": node.color})
    return True


def make_claim_from_quote(view, node):
    """Create a Claim beside a quote, linked by Supports, so the evidence stays evidence."""
    if not node:
        return None
    from gui.workspace.workspace_items import Edge, Node
    registry = _registry(view)
    claim_bp = registry.get_entity_blueprint(CLAIM_TYPE)
    supports = registry.get_relation_blueprint("relation.supports")
    text = (node.note or "").strip() or (node.quote or "").strip()
    view.save_state_for_undo()
    claim = Node(
        f"custom_{uuid.uuid4()}", quote="", note=text, color=claim_bp.default_properties.get("color", "#7f4f24"),
        is_custom=True, width=200, height=90, node_type_id="workspace.node.text",
        node_type_registry=view.workspace_node_types, action_registry=view.workspace_actions,
        ontology_registry=registry, entity_type=claim_bp.type_key,
        entity_properties=claim_bp.build_default_properties({"text": text, "note_text": text}),
        entity_state=claim_bp.build_default_state({"is_verified": True, "ai_generated": False, "origin": "human"}),
        media_asset_service=getattr(view._ctx, "media_asset_service", None),
        data_provider_registry=getattr(view._ctx, "data_provider_registry", None),
    )
    claim.setPos(node.pos() + QPointF(node.rect().width() + CLAIM_OFFSET_X, 0))
    view.scene_obj.addItem(claim)
    view.nodes[claim.node_id] = claim
    if registry.validate_relation(supports.type_key, node.entity_type, claim_bp.type_key):
        edge = Edge(node, claim, supports.display_name, relation_type=supports.type_key,
                    relation_properties=supports.build_default_properties(),
                    relation_state=supports.build_default_state({"origin": "workspace"}))
        view.scene_obj.addItem(edge)
        view.edges.append(edge)
        view._emit_edge_added(edge_model_from_edge(edge))
    view._similarity_signature = None
    view._refresh_graph_annotations()
    view._mark_workspace_dirty(autosave=True)
    view.scene_obj.clearSelection()
    claim.setSelected(True)
    claim.refresh_layout()
    QTimer.singleShot(0, view, lambda: shiboken6.isValid(claim) and claim.trigger_edit())
    return claim
