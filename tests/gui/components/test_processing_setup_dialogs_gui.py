"""Headless checks: import dialog and AI Setup card read the live backend.

No ``__init__.py`` here on purpose — a ``tests/gui`` package would shadow the
application's ``gui`` package.
"""
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.registries.intelligence_stage_registry import (
    IntelligenceStageRegistry, builtin_stage_specs,
)
from core.services.intelligence.processing_plan_service import ProcessingPlanService
from core.services.intelligence.processing_policy_service import ProcessingPolicyService
from gui.components.dialogs.processing_import_dialog import ProcessingImportDialog
from gui.components.sentence_role_setup_card import SentenceRoleSetupCard, status_text

APP = QApplication.instance() or QApplication([])


def _ctx():
    registry = IntelligenceStageRegistry()
    for spec in builtin_stage_specs():
        registry.register(spec)
    policy = ProcessingPolicyService(stage_registry=registry)
    formats = SimpleNamespace(
        detect_source_type=lambda path: "csv" if path.endswith(".csv") else "pdf",
        get=lambda kind: SimpleNamespace(category="data" if kind == "csv" else "document"),
    )
    return SimpleNamespace(
        intelligence_stage_registry=registry, processing_policy_service=policy,
        processing_plan_service=ProcessingPlanService(policy, registry),
        source_format_registry=formats,
        project_manager=SimpleNamespace(get_all_tags=lambda: [
            {"id": 1, "name": "Law", "color": "#123456", "parent_tag_id": None},
        ]),
    )


def test_import_dialog_lists_registry_stages_and_previews_each_source_type():
    dialog = ProcessingImportDialog("balanced", app_context=_ctx(),
                                    paths=["/a/paper.pdf", "/a/votes.csv"])
    assert "claims" in dialog.checks and "tables" in dialog.checks
    text = dialog.preview.text()
    assert "Documents" in text and "Data files" in text
    assert dialog.checks["claims"].isChecked()
    dialog.override_group.setChecked(True)
    dialog.checks["claims"].setChecked(False)
    assert dialog.selection()["stage_overrides"] == {"claims": False}
    dialog.close()


def test_import_dialog_can_add_and_select_a_new_tag_without_reopening():
    from core.events.domains.metadata_events import TagEvent, TagEventPayload
    dialog = ProcessingImportDialog("balanced", app_context=_ctx(), paths=["/a/paper.pdf"])
    dialog.tag_group.setChecked(True)
    dialog._pending_tag_name = "Treaties"
    dialog._handle_tag_data(TagEvent.ALL_TAGS, TagEventPayload(tags=[
        {"id": 1, "name": "Law", "color": "#123456", "parent_tag_id": None},
        {"id": 2, "name": "Treaties", "color": "#abcdef", "parent_tag_id": 1},
    ]))
    assert dialog.selection()["tag_ids"] == [2]
    assert dialog.tag_choices.model.choices[1]["label"] == "Treaties"
    dialog.close()


def test_role_card_states_the_heuristic_is_active_without_models():
    classifier = SimpleNamespace(status=lambda _enabled=True: {
        "active": "Built-in heuristic (no model)", "custom_model_installed": False,
        "enhancer_installed": False, "enhancer_enabled": False, "custom_model_error": ""})
    settings = {}
    policy = SimpleNamespace(get_project_settings=lambda: settings,
                             set_project_settings=settings.update)
    from core.services.intelligence.model_readiness_service import ModelReadinessService
    from tests.services.intelligence.test_reference_notes_gui import wait_for
    context = SimpleNamespace(sentence_classifier_service=classifier, processing_policy_service=policy,
        model_readiness_service=ModelReadinessService(None, None, classifier, policy))
    card = SentenceRoleSetupCard(context, {})
    wait_for(lambda: not card._reader.busy)
    assert "Built-in heuristic" in card.status.text()
    assert "not an error" in card.status.text()
    assert not card.use_enhancer.isEnabled()  # nothing to enable until installed
    card.close()


def test_status_text_reports_installed_but_disabled_enhancer():
    text = status_text({"active": "Built-in heuristic (no model)", "enhancer_installed": True,
                        "enhancer_enabled": False, "custom_model_installed": False})
    assert "switched off" in text
