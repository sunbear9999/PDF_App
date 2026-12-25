"""Headless checks for the artifact correction and citation inspection flow."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QTreeWidget

from gui.components.artifact_inspector import ArtifactInspector
from gui.components.dialogs.artifact_editor_dialog import ArtifactEditorDialog
from gui.components.typed_list_editor import TypedListEditor
from gui.components.nullable_confidence_editor import NullableConfidenceEditor
from gui.docks.intelligence_dock import IntelligenceDockWidget


def _app():
    return QApplication.instance() or QApplication([])


def test_editor_exposes_typed_role_and_date_without_unlocking_provenance():
    _app()
    row = {
        "artifact_id": "date:1", "artifact_type": "date_mention",
        "exact_text": "In 1999 the vote occurred.", "normalized_text": "",
        "metadata": {"certainty": "likely"}, "locator": {"page": 3},
        "source_id": "source:1", "review_state": "unreviewed",
        "confidence": 0.7, "status": "complete",
    }
    dialog = ArtifactEditorDialog(row, source_choices=[("source:1", "Paper")])
    assert isinstance(dialog.controls["artifact_type"], QComboBox)
    assert isinstance(dialog.controls["metadata.certainty"], QComboBox)
    assert not dialog.controls["locator.page"].isEnabled()
    dialog.controls["metadata.normalized_date"].setText("1999")
    assert dialog.changes()["metadata"]["normalized_date"] == "1999"
    dialog.close()


def test_nested_list_editor_uses_typed_rows_instead_of_json():
    _app()
    editor = TypedListEditor([{"name": "Alice", "count": 2}])
    assert editor.value() == [{"name": "Alice", "count": 2}]
    editor.rows[0][1].children["count"].editor.setValue(3)
    assert editor.value() == [{"name": "Alice", "count": 3}]
    editor._append({"name": "Bob", "count": 1})
    assert len(editor.value()) == 2
    editor._remove(editor.rows[0][0])
    assert editor.value() == [{"name": "Bob", "count": 1}]
    editor.close()


def test_editing_a_nullable_artifact_does_not_change_locked_provenance():
    _app()
    dialog = ArtifactEditorDialog({
        "artifact_id": "entity:1", "artifact_type": "entity",
        "exact_text": "Original", "normalized_key": None,
        "source_id": None, "source_path": None,
        "confidence": None, "locator": {"page": None},
        "metadata": {"entity_type": "PERSON"},
    }, source_choices=[("s1", "Paper")], entity_types=["PERSON", "ORG"])
    types = dialog.controls["metadata.entity_type"]
    types.setCurrentIndex(types.findData("ORG"))          # shown as "Organisation (ORG)"
    assert dialog.changes() == {"metadata": {"entity_type": "ORG"}}
    confidence = dialog.controls["confidence"]
    assert isinstance(confidence, NullableConfidenceEditor)
    confidence.known.setChecked(True)
    confidence.number.setValue(0.82)
    assert dialog.changes()["confidence"] == 0.82
    dialog.close()


def test_legacy_model_score_is_not_silently_clamped_during_another_edit():
    _app()
    dialog = ArtifactEditorDialog({
        "artifact_id": "segment:1", "artifact_type": "transcript_segment",
        "exact_text": "Original", "confidence": -0.4,
        "metadata": {"class_label": "claim"},
    })
    dialog.controls["metadata.class_label"].setCurrentText("evidence")
    assert "confidence" not in dialog.changes()
    dialog.close()


def test_inspector_defaults_to_readable_fields_and_citations_group_by_entry():
    _app()
    inspector = ArtifactInspector()
    inspector.show_record({
        "artifact_id": "entry:1", "artifact_type": "citation_entry",
        "exact_text": "Smith (2020)", "metadata": {"year": 2020},
    })
    assert not inspector.raw.isVisible()
    assert any(label.text() == "2020" for label in
               inspector.scroll.widget().findChildren(QLabel))
    tree = QTreeWidget()
    proxy = type("DockProxy", (), {
        "_rows": {"citations": (tree, inspector)},
        "_source_title": lambda self, source_id: source_id or "",
        "_active_view": lambda self, view_id: view_id == "citations",
    })()
    entry = {
        "artifact_id": "entry:1", "artifact_type": "citation_entry",
        "exact_text": "Smith (2020)", "source_id": "s1",
    }
    cite = {
        "artifact_id": "cite:1", "artifact_type": "in_text_citation",
        "exact_text": "(Smith, 2020)", "source_id": "s1",
        "metadata": {"raw_text": "(Smith, 2020)"},
    }
    IntelligenceDockWidget._fill_citations(
        proxy, [entry, cite], {"cite:1": "entry:1"}
    )
    assert tree.topLevelItemCount() == 1
    assert tree.topLevelItem(0).childCount() == 1
    assert tree.topLevelItem(0).child(0).text(1) == "(Smith, 2020)"
    tree.close()
    inspector.close()
