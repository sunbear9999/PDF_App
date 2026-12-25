"""One dialog to edit a connection: its type, fields, description and direction.

It replaces the separate type and attribute dialogs. Types are grouped (Evidence,
Argument, Question, ...) and only valid ones are listed, each with its help line. A live
sentence reads the connection with the two cards' titles. Fields get the widget their
definition asks for: a labelled slider for 0-1 values, a dropdown, a toggle, or a
sentence choice; system fields are read-only and hidden fields are skipped. Saving
merges into the existing properties (see ``connection_inspector``), so nothing the
dialog does not show is lost. Swapping direction keeps the edge id. A Follow-up is
always stored with the follow-up as the source: choosing the other sentence swaps the
endpoints and records ``orientation_canonicalized``.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QMessageBox, QPlainTextEdit, QPushButton, QSlider, QVBoxLayout, QWidget)

from core.models.ontology_model import RelationType
from core.ontology import rollup_contract as C
from core.ontology.connect_suggestions import sentence as fill_sentence
from gui.managers.dialog_manager import exec_as_modal
from gui.theme.theme import ThemeManager
from gui.utils.dialog_helpers import style_dialog_with_theme
from gui.workspace import connection_inspector as CI
from gui.workspace.type_pickers import node_title
from gui.icons import with_icon

FOLLOW_UP = RelationType.FOLLOW_UP.value
DESCRIPTION_KEY = "description"
_WORDS = ((0.7, "Strong"), (0.4, "Moderate"), (0.0, "Weak"))


def editable_relations(registry, edge):
    """Valid, non-deprecated types for this pair, plus the edge's current type."""
    rows = [rel for rel in CI.valid_relations_for_edge(registry, edge)
            if not getattr(rel, "deprecated", False) or rel.type_key == edge.relation_type]
    return sorted(rows, key=lambda rel: (rel.group or "~", rel.type_key == "relation.basic", rel.display_name))


def direction_sentences(a, b):
    return {C.DIRECTION_SOURCE_FOLLOWS: f"{a} is a follow-up to {b}",
            C.DIRECTION_TARGET_FOLLOWS: f"{b} is a follow-up to {a}",
            C.DIRECTION_RELATED: "Related, no dependency"}


class _Control:
    """A field control that returns the untouched original unless the user changed it."""

    def __init__(self, field, current, has_current, widget, read, is_dirty=None):
        self.field, self.original, self.has_current, self.widget, self._read = field, current, has_current, widget, read
        self._dirty, self._is_dirty = False, is_dirty

    @property
    def dirty(self):
        return self._is_dirty() if self._is_dirty else self._dirty

    @dirty.setter
    def dirty(self, value):
        self._dirty = bool(value)

    def touch(self, *_):
        self._dirty = True

    def value(self):
        return self.original if self.has_current and not self.dirty else self._read()


def _slider(parent, field, current):
    box = QWidget(parent)
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    slider = QSlider(Qt.Orientation.Horizontal, box)
    slider.setRange(0, 100)
    value = C.as_unit(current, C.as_unit(field.default, 0.0))
    slider.setValue(int(round((value or 0.0) * 100)))
    word = QLabel(box)
    word.setMinimumWidth(110)

    def show(number):
        unit = number / 100.0
        word.setText(f"{next(w for t, w in _WORDS if unit >= t)} ({number}%)")
    show(slider.value())
    slider.valueChanged.connect(show)
    row.addWidget(slider, 1)
    row.addWidget(word)
    return box, slider, (lambda: slider.value() / 100.0)


class ConnectionEditor(QDialog):
    def __init__(self, parent, edge, registry, theme=None):
        super().__init__(parent)
        self.edge, self.registry, self.swapped = edge, registry, False
        self.relations = editable_relations(registry, edge)
        self.controls = []
        self.setWindowTitle("Edit Connection")
        self.setMinimumWidth(500)
        layout = QVBoxLayout(self)
        self.type_combo = QComboBox(self)
        group = None
        for rel in self.relations:
            if rel.group != group:
                group = rel.group
                self.type_combo.addItem(f"— {group or 'Other'} —", None)
                header = self.type_combo.model().item(self.type_combo.count() - 1)
                header.setEnabled(False)
            self.type_combo.addItem(rel.display_name, rel.type_key)
            self.type_combo.setItemData(self.type_combo.count() - 1, rel.help or rel.description, Qt.ItemDataRole.ToolTipRole)
        index = self.type_combo.findData(edge.relation_type)
        self.type_combo.setCurrentIndex(index if index >= 0 else 1)
        layout.addWidget(self.type_combo)
        self.help_label = QLabel(self)
        self.help_label.setWordWrap(True)
        layout.addWidget(self.help_label)
        self.sentence_label = QLabel(self)
        self.sentence_label.setWordWrap(True)
        self.sentence_label.setStyleSheet("font-weight: bold; padding: 6px 0;")
        layout.addWidget(self.sentence_label)
        self.form_host = QWidget(self)
        self.form = QFormLayout(self.form_host)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        layout.addWidget(self.form_host)
        row = QHBoxLayout()
        self.swap_button = with_icon(QPushButton("Swap direction", self), "swap")
        self.swap_button.setToolTip("Point the connection the other way. The connection keeps its identity.")
        self.swap_button.clicked.connect(self._swap)
        row.addWidget(self.swap_button)
        row.addStretch(1)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.type_combo.currentIndexChanged.connect(self._rebuild)
        self._rebuild()
        style_dialog_with_theme(self, theme or ThemeManager().get_theme())

    # -- state ---------------------------------------------------------------
    def relation(self):
        key = self.type_combo.currentData()
        return next((rel for rel in self.relations if rel.type_key == key), None)

    def endpoints(self):
        a, b = self.edge.source_node, self.edge.dest_node
        return (b, a) if self.swapped else (a, b)

    def _titles(self):
        a, b = self.endpoints()
        return node_title(a), node_title(b)

    def _swap(self):
        self.swapped = not self.swapped
        self._rebuild(keep_values=True)

    def _current_values(self, relation):
        old = self.registry.get_relation_blueprint(self.edge.relation_type)
        if relation.type_key == self.edge.relation_type:
            return dict(self.edge.relation_properties or {})
        return CI.merge_relation_properties(relation, self.edge.relation_properties, {}, old_blueprint=old)

    # -- form ----------------------------------------------------------------
    def _rebuild(self, *_, keep_values=False):
        relation = self.relation()
        if relation is None:
            return
        kept = {c.field.key: c.value() for c in self.controls if c.dirty} if keep_values else {}
        while self.form.rowCount():
            self.form.removeRow(0)
        self.controls = []
        self.help_label.setText(relation.help or relation.description or "")
        a, b = self._titles()
        self.sentence_label.setText(fill_sentence(relation, a, b))
        values = self._current_values(relation)
        defaults = relation.build_default_properties()
        fields = [f for f in relation.fields if not f.hidden]
        fields.sort(key=lambda f: f.key == DESCRIPTION_KEY)  # description box last
        for field in fields:
            has_current = field.key in values
            current = values.get(field.key) if has_current else defaults.get(field.key, field.default)
            control = self._control(field, current, has_current, a, b)
            if field.key in kept:
                control.original, control.has_current, control.dirty = kept[field.key], True, False
                self._set_widget(control, kept[field.key])
            self.controls.append(control)
            label = QLabel(field.label, self.form_host)
            if field.help:
                label.setToolTip(field.help)
                control.widget.setToolTip(field.help)
            self.form.addRow(label, control.widget)

    def _set_widget(self, control, value):
        widget = control.widget
        if isinstance(widget, QComboBox):
            index = widget.findData(value)
            if index >= 0:
                widget.blockSignals(True)
                widget.setCurrentIndex(index)
                widget.blockSignals(False)

    def _control(self, field, current, has_current, a, b):
        parent = self.form_host
        if field.system:
            label = QLabel("" if current is None else str(current), parent)
            label.setEnabled(False)
            return _Control(field, current, True, label, lambda: current)
        if field.key == DESCRIPTION_KEY:
            box = QPlainTextEdit(parent)
            box.setPlaceholderText("Why are these two connected? Shown when you hover the line.")
            box.setPlainText("" if current is None else str(current))
            box.setFixedHeight(64)
            control = _Control(field, current, has_current, box, box.toPlainText)
            box.textChanged.connect(control.touch)
            return control
        if field.widget == "sentence_choice" and field.choices:
            combo = QComboBox(parent)
            sentences = direction_sentences(a, b)
            for choice in field.choices:
                combo.addItem(sentences.get(choice, str(choice)), choice)
            combo.setCurrentIndex(max(0, combo.findData(current)))
            control = _Control(field, current, has_current, combo, combo.currentData)
            combo.currentIndexChanged.connect(control.touch)
            return control
        if field.widget == "toggle" or field.value_type == "bool":
            box = QCheckBox(parent)
            box.setChecked(bool(current))
            control = _Control(field, current, has_current, box, box.isChecked)
            box.toggled.connect(control.touch)
            return control
        if field.widget == "slider" or (field.value_type in {"float", "number"} and CI._is_unit_field(field) and not field.choices):
            box, slider, read = _slider(parent, field, current)
            control = _Control(field, current, has_current, box, read)
            slider.valueChanged.connect(control.touch)
            return control
        editor = CI._FieldEditor(parent, field, current, has_current)
        return _Control(field, current, has_current, editor.widget, editor.value, is_dirty=lambda: editor.dirty)

    def values(self):
        return {c.field.key: c.value() for c in self.controls if not c.field.system}


def _canonical_follow_up(properties, swap):
    """Follow-ups are stored with the follow-up as the source; returns (properties, swap)."""
    if properties.get("relation_direction") == C.DIRECTION_TARGET_FOLLOWS:
        properties["relation_direction"] = C.DIRECTION_SOURCE_FOLLOWS
        properties["orientation_canonicalized"] = True
        properties["original_direction"] = C.DIRECTION_TARGET_FOLLOWS
        swap = not swap
    return properties, swap


def swap_endpoints(edge):
    edge.source_node, edge.dest_node = edge.dest_node, edge.source_node
    edge.update_position()


def apply_editor_result(view, edge, registry, relation, edited, swap, checkpoint=True):
    """Merge, canonicalize and apply; one undo step (none when ``checkpoint`` is False), edge id unchanged."""
    old = registry.get_relation_blueprint(getattr(edge, "relation_type", "relation.basic"))
    changed_type = old is not None and old.type_key != relation.type_key
    carried = CI.merge_relation_properties(relation, edge.relation_properties, {}, old_blueprint=old if changed_type else None)
    properties = CI.merge_relation_properties(relation, carried, edited)
    label = CI.edge_label_after(edge, old, relation) if changed_type else None
    if changed_type and properties.get("label") in (old.display_name, old.build_default_properties().get("label")):
        properties["label"] = label
    if relation.type_key == FOLLOW_UP:
        properties, swap = _canonical_follow_up(properties, swap)
    if swap:
        if checkpoint:
            view.save_state_for_undo()
        swap_endpoints(edge)
        view._emit_edge_updated(edge.edge_id, {"source_id": edge.source_node.node_id, "target_id": edge.dest_node.node_id})
    CI._apply(view, edge, relation, properties, old_type=old.type_key if changed_type else None, label=label,
              checkpoint=checkpoint and not swap)


def _alive(edge) -> bool:
    try:
        import shiboken6
        return shiboken6.isValid(edge) and shiboken6.isValid(edge.text_item) and edge.scene() is not None
    except (ImportError, AttributeError):
        return True


def edit_connection(view, edge, registry, theme=None, checkpoint=True):
    if not registry or not edge:
        return False
    if not editable_relations(registry, edge):
        QMessageBox.warning(view, "No Valid Connection", "No registered relation can connect these node types.")
        return False
    dialog = ConnectionEditor(view, edge, registry, theme)
    if exec_as_modal(dialog) != QDialog.DialogCode.Accepted:
        return False
    relation = dialog.relation()
    if relation is None or not _alive(edge):
        return False   # the edge was removed (e.g. the board reloaded) while the window was open
    apply_editor_result(view, edge, registry, relation, dialog.values(), dialog.swapped, checkpoint)
    return True


def keep_suggestion(view, edge):
    """A suggested Similar To link becomes a normal, solid link."""
    from gui.workspace import edge_style
    view.save_state_for_undo()
    edge.relation_state = {**dict(edge.relation_state or {}), "kept": True}
    edge_style.apply(edge)
    view._mark_workspace_dirty(autosave=True)
    view._emit_edge_updated(edge.edge_id, {"relation_state": dict(edge.relation_state)})


def dismiss_suggestion(view, edge):
    view.save_state_for_undo()
    view.delete_edge(edge)
