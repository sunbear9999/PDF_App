"""Edit a workspace connection's type and fields without losing what it already holds.

Saving merges the edited fields into the edge's existing properties; it never rebuilds
them from blueprint defaults, so custom labels, colours, view ids and keys added by
imports survive. Values are read tolerantly (blank, "high", "80%"), and a field the
user does not touch keeps its original value exactly.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel,
                               QLineEdit, QMessageBox, QSpinBox, QVBoxLayout)

from core.ontology.rollup_contract import as_unit
from gui.managers.dialog_manager import exec_as_modal
from gui.theme.theme import ThemeManager
from gui.utils.dialog_helpers import style_dialog_with_theme

STYLE_KEYS = ("label", "color", "line_style", "icon", "weight")


def merge_relation_properties(new_blueprint, existing, edited, old_blueprint=None):
    """Existing properties, plus defaults the new type adds, plus the edited fields.

    When the type changes, style keys still equal to the old type's defaults follow the
    new type, and the old type's own field keys move to ``legacy_properties``.
    """
    existing = dict(existing or {})
    result = dict(existing)
    if old_blueprint is not None and old_blueprint.type_key != new_blueprint.type_key:
        old_defaults = old_blueprint.build_default_properties()
        new_defaults = new_blueprint.build_default_properties()
        for key in STYLE_KEYS:
            if key in result and result.get(key) == old_defaults.get(key) and key in new_defaults:
                result[key] = new_defaults[key]
        new_keys = {field.key for field in new_blueprint.fields}
        legacy = dict(result.get("legacy_properties") or {})
        for field in old_blueprint.fields:
            if field.key not in new_keys and field.key in result:
                legacy[field.key] = result.pop(field.key)
        if legacy:
            result["legacy_properties"] = legacy
    for key, value in new_blueprint.build_default_properties().items():
        result.setdefault(key, value)
    result.update(edited or {})
    return result


def _is_unit_field(field):
    return field.minimum is not None and field.maximum is not None and field.minimum >= 0 and field.maximum <= 1


def _number(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class _FieldEditor:
    """One form row that returns the untouched original unless the user changed it."""

    def __init__(self, parent, field, current, has_current):
        self.field, self.original, self.has_current, self.dirty = field, current, has_current, False
        if field.choices:
            self.widget = QComboBox(parent)
            choices = list(field.choices)
            if has_current and current not in choices and current not in (None, ""):
                self.widget.addItem(f"{current} (current)", current)
            for choice in choices:
                self.widget.addItem(str(choice), choice)
            index = self.widget.findData(current) if has_current else self.widget.findData(field.default)
            self.widget.setCurrentIndex(max(0, index))
            self.widget.currentIndexChanged.connect(self._touch)
        elif field.value_type in {"float", "number"}:
            self.widget = QDoubleSpinBox(parent)
            self.widget.setDecimals(3)
            self.widget.setSingleStep(0.05)
            low = field.minimum if field.minimum is not None else -1_000_000
            high = field.maximum if field.maximum is not None else 1_000_000
            self.widget.setRange(float(low), float(high))
            fallback = _number(field.default, 0.0)
            value = as_unit(current, fallback) if _is_unit_field(field) else _number(current, fallback)
            self.widget.setValue(float(value if value is not None else fallback))
            self.widget.valueChanged.connect(self._touch)
        elif field.value_type in {"int", "integer"}:
            self.widget = QSpinBox(parent)
            self.widget.setRange(int(field.minimum if field.minimum is not None else -1_000_000),
                                 int(field.maximum if field.maximum is not None else 1_000_000))
            self.widget.setValue(int(_number(current, _number(field.default, 0))))
            self.widget.valueChanged.connect(self._touch)
        else:
            self.widget = QLineEdit(parent)
            self.widget.setText("" if current is None else str(current))
            self.widget.textEdited.connect(self._touch)
        self.widget.setMinimumWidth(220)

    def _touch(self, *_):
        self.dirty = True

    def value(self):
        if self.has_current and not self.dirty:
            return self.original
        if isinstance(self.widget, QComboBox):
            return self.widget.currentData()
        if isinstance(self.widget, (QDoubleSpinBox, QSpinBox)):
            return self.widget.value()
        return self.widget.text()


def prompt_relation_fields(parent, relation, current_values=None, theme=None):
    """Ask for a relation's fields. Returns the field values, {} if it has none, or None on cancel."""
    fields = list(getattr(relation, "fields", []) or [])
    if not fields:
        return {}
    current_values = dict(current_values or {})
    dialog = QDialog(parent)
    dialog.setWindowTitle(f"{relation.display_name} Details")
    dialog.setMinimumWidth(460)
    layout = QVBoxLayout(dialog)
    if relation.description:
        hint = QLabel(relation.description, dialog)
        hint.setWordWrap(True)
        layout.addWidget(hint)
    form = QFormLayout()
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
    defaults = relation.build_default_properties()
    editors = []
    for field in fields:
        has_current = field.key in current_values
        current = current_values.get(field.key) if has_current else defaults.get(field.key, field.default)
        editor = _FieldEditor(dialog, field, current, has_current)
        editors.append(editor)
        form.addRow(field.label, editor.widget)
    layout.addLayout(form)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dialog)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    style_dialog_with_theme(dialog, theme or ThemeManager().get_theme())
    if exec_as_modal(dialog) != QDialog.DialogCode.Accepted:
        return None
    return {editor.field.key: editor.value() for editor in editors}


def valid_relations_for_edge(registry, edge):
    if not registry or not edge or not edge.source_node or not edge.dest_node:
        return []
    source_type = getattr(edge.source_node, "entity_type", "entity.text")
    target_type = getattr(edge.dest_node, "entity_type", "entity.text")
    relations = [rel for rel in registry.all_relations() if rel.allows(source_type, target_type)]
    return sorted(relations, key=lambda rel: (rel.type_key == "relation.basic", rel.display_name))


def edge_label_after(edge, old_blueprint, new_blueprint):
    """Keep a label the user typed; follow the type only while it is still the old default."""
    current = (getattr(edge, "label_text", "") or "").strip()
    if old_blueprint is None or old_blueprint.type_key == new_blueprint.type_key:
        return current or new_blueprint.display_name
    old_defaults = {old_blueprint.display_name, str(old_blueprint.build_default_properties().get("label") or "")}
    return new_blueprint.display_name if not current or current in old_defaults else current


def _apply(view, edge, relation, properties, old_type=None, label=None, checkpoint=True):
    if checkpoint:
        view.save_state_for_undo()
    edge.relation_type = relation.type_key
    edge.relation_properties = properties
    edge.relation_state = relation.build_default_state(dict(edge.relation_state or {}))
    edge.label_text = label or (getattr(edge, "label_text", "") or "").strip() or relation.display_name
    edge.text_item.setPlainText(edge.label_text)
    if hasattr(edge, "refresh_relation_delegate"):
        edge.refresh_relation_delegate()
    edge.update_position()
    from gui.workspace import edge_style
    edge_style.apply(edge)
    view._refresh_graph_annotations()
    view._mark_workspace_dirty(autosave=True)
    changes = {"relation_properties": dict(edge.relation_properties), "label": edge.label_text}
    if old_type is not None:
        changes.update(relation_type=edge.relation_type, previous_relation_type=old_type,
                       relation_state=dict(edge.relation_state))
    view._emit_edge_updated(edge.edge_id, changes)


def change_edge_type(view, edge, registry, theme=None):
    """Menu entry point: the unified connection editor (type, fields, description, direction)."""
    from gui.workspace.connection_editor import edit_connection
    return edit_connection(view, edge, registry, theme)


def edit_edge_attributes(view, edge, registry, theme=None):
    """Menu entry point: the same unified editor as ``change_edge_type``."""
    from gui.workspace.connection_editor import edit_connection
    return edit_connection(view, edge, registry, theme)
