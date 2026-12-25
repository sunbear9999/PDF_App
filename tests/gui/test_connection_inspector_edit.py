"""Editing a connection keeps its label, colour and extra keys, and reads odd values safely."""
import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox

from core.ontology.registry import OntologyRegistry
from gui.workspace.connection_inspector import _FieldEditor, edge_label_after, merge_relation_properties


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


def _bp(key):
    return OntologyRegistry().get_relation_blueprint(key)


def test_edit_merges_instead_of_rebuilding_from_defaults():
    supports = _bp("relation.supports")
    existing = {"label": "backs up", "color": "#123456", "view_ids": ["3"], "imported_from": "analysis",
                "strength": 0.4, "confidence": "high"}
    merged = merge_relation_properties(supports, existing, {"strength": 0.9})
    assert merged["label"] == "backs up" and merged["color"] == "#123456"
    assert merged["view_ids"] == ["3"] and merged["imported_from"] == "analysis"
    assert merged["strength"] == 0.9 and merged["confidence"] == "high"


def test_type_change_moves_old_fields_to_legacy_and_follows_default_style():
    supports, follow_up = _bp("relation.supports"), _bp("relation.follow_up")
    existing = supports.build_default_properties({"strength": 0.3, "note": "kept"})
    merged = merge_relation_properties(follow_up, existing, {}, old_blueprint=supports)
    assert merged["legacy_properties"]["strength"] == 0.3
    assert merged["color"] == follow_up.build_default_properties()["color"]
    assert merged["note"] == "kept" and "priority" in merged


def test_label_typed_on_canvas_survives_a_type_change():
    class Edge:
        label_text = "my own words"
    assert edge_label_after(Edge(), _bp("relation.supports"), _bp("relation.contradicts")) == "my own words"
    Edge.label_text = "Supports"
    assert edge_label_after(Edge(), _bp("relation.supports"), _bp("relation.contradicts")) == "Contradicts"


def test_unreadable_values_do_not_crash_and_survive_untouched(app):
    supports = _bp("relation.supports")
    confidence = next(field for field in supports.fields if field.key == "confidence")
    editor = _FieldEditor(None, confidence, "high", True)
    assert isinstance(editor.widget, QDoubleSpinBox) and editor.widget.value() == pytest.approx(0.9)
    assert editor.value() == "high"
    blank = _FieldEditor(None, confidence, "", True)
    assert blank.widget.value() == pytest.approx(1.0)
    editor.widget.setValue(0.25)
    assert editor.value() == pytest.approx(0.25)


def test_unknown_choice_is_kept_as_current_option(app):
    priority = next(field for field in _bp("relation.follow_up").fields if field.key == "priority")
    editor = _FieldEditor(None, priority, "urgent", True)
    assert isinstance(editor.widget, QComboBox) and editor.widget.currentData() == "urgent"
    assert editor.value() == "urgent"
