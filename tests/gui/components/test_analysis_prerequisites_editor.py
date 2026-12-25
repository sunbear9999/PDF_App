"""Typed custom prerequisites and active selection controls round-trip as shown."""
from unittest.mock import patch

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QPushButton
from core.events.event_bus import EventBus
from core.models.intelligence_models import StageSpec
from core.registries.intelligence_stage_registry import IntelligenceStageRegistry, builtin_stage_specs
from core.services.intelligence.artifact_service import ArtifactService
from gui.docks.unified_research.components.template_editor import TemplateEditorDialog
from gui.managers.keybinding_registry import build_builtin_key_specs
from gui.registry.action_spec import ActionRegistry
from tests.gui.components.test_analysis_contract_editor import context, isolated_registry_contents
from tests.gui.components.test_intelligence_browsing_gui import APP


@pytest.fixture
def dialog():
    ctx = context()
    ctx.bus, ctx.action_registry = EventBus(), ActionRegistry()
    stages = IntelligenceStageRegistry()
    for stage in builtin_stage_specs():
        stages.register(stage)
    ctx.analysis_mode_registry.stage_registry = stages
    ctx.artifact_service = ArtifactService(ctx.project_manager)
    ctx.project_manager.bus = ctx.bus
    dlg = TemplateEditorDialog(ctx)
    try:
        yield dlg
    finally:
        dlg.close()
        dlg.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        APP.processEvents()


def check(widget, identity, enabled=True):
    model = widget.model
    row = next(index for index, choice in enumerate(model.choices) if choice['id'] == identity)
    assert model.setData(model.index(row), Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked,
                         Qt.ItemDataRole.CheckStateRole)


def test_multiple_typed_groups_are_editable_and_saved_exactly_as_previewed(dialog):
    editor = dialog.prerequisites
    editor.load({'required_stages': ['sections'], 'artifact_requirements': []})
    assert 'No required artifact groups' in dialog.validation_label.text()
    editor.add_group()
    assert not dialog.btn_save.isEnabled()
    check(editor.types, 'sentence')
    check(editor.types, 'argument_unit')
    editor.match.setCurrentIndex(editor.match.findData('all'))
    editor.scope.setCurrentIndex(editor.scope.findData('each_source'))
    editor.add_group()
    check(editor.types, 'table')
    check(editor.types, 'transcript_segment')
    assert dialog.btn_save.isEnabled()
    dialog.title_input.setText('Typed prerequisites')
    expected = editor.value()
    with patch('gui.docks.unified_research.components.template_editor.QMessageBox.information'):
        dialog._save_current()
    saved = dialog.pm.save_analysis_templates.call_args.args[0][0]
    assert saved['artifact_requirements'] == expected['artifact_requirements']
    assert saved['required_stages'] == ['sections']
    spec = dialog.modes.validate(dialog.modes.saved_template_spec(saved))
    assert spec.artifact_requirements == expected['artifact_requirements']
    assert spec.artifact_requirements[0]['scope'] == 'each_source'
    assert spec.artifact_requirements[1]['match'] == 'any'


def test_removing_all_groups_and_stages_is_explicit_and_does_not_reintroduce_legacy_defaults(dialog):
    editor = dialog.prerequisites
    editor.load({})
    editor.remove_group()
    for stage in list(editor.stages.selected()):
        check(editor.stages, stage, False)
    value = editor.value()
    assert value == dict(required_stages=[], artifact_requirements=[], required_artifact_types=[])
    spec = dialog._selection_spec(dialog._selection_contract())
    assert spec.required_stages == spec.artifact_requirements == []
    assert 'no automatic passes' in dialog.validation_label.text()
    assert dialog.btn_save.isEnabled()


def test_registry_extensions_appear_live_and_unload_requires_explicit_replacement(dialog):
    editor, ctx = dialog.prerequisites, dialog.ctx
    ctx.artifact_service.register_artifact_type('plugin.fact', {'plugin_id': 'p', 'description': 'A supplied fact'})
    ctx.analysis_mode_registry.stage_registry.register(StageSpec(id='plugin_scan', output_artifact_types=['plugin.fact']), 'p')
    ctx.bus.plugin_loaded.emit('p')
    assert 'plugin.fact' in {choice['id'] for choice in editor.types.model.choices}
    editor.load({'required_stages': ['plugin_scan'], 'artifact_requirements': [
        {'artifact_types': ['plugin.fact'], 'match': 'any', 'scope': 'selection'}]})
    assert editor.value()['required_stages'] == ['plugin_scan']
    ctx.analysis_mode_registry.stage_registry.unregister('plugin_scan')
    ctx.artifact_service.unregister_artifact_type('plugin.fact', plugin_id='p')
    ctx.bus.plugin_unloaded.emit('p')
    assert editor.stages.unavailable() == ['plugin_scan']
    assert editor.types.unavailable() == ['plugin.fact']
    assert not dialog.btn_save.isEnabled()
    assert editor.groups.groups[0]['artifact_types'] == ['plugin.fact']
    check(editor.stages, 'plugin_scan', False)
    check(editor.types, 'plugin.fact', False)
    check(editor.types, 'sentence')
    assert editor.value()['artifact_requirements'][0]['artifact_types'] == ['sentence']
    assert dialog.btn_save.isEnabled()


def test_small_caps_goal_and_custom_legacy_limits_round_trip_without_silent_overwrites(dialog):
    template = dict(id='custom', title='Original', instructions='Old goal', node_types=['entity.claim', 'entity.quote'],
                    relation_types=['relation.supports'], graph_contract={'min_proposition_nodes': 2},
                    limits={'num_ctx': 4096, 'chunk_num_predict': 111, 'custom_limit': 99},
                    chunk_prompt_key='Plugin Chunk Prompt', required_stages=[], artifact_requirements=[])
    dialog.templates = [template]
    dialog._load_template_list()
    dialog._on_template_selected(dialog.list_widget.item(0))
    dialog.max_sections.setValue(1)
    dialog.max_analysis_quotes.setValue(1)
    dialog.quotes_per_chunk.setValue(1)
    dialog.inst_input.setPlainText('Inspect this revised research goal.')
    expected = dict(quotes_per_section=1, max_sections=1, max_quotes=1)
    contract = dialog._selection_contract()
    assert contract['evidence_selection'] == expected
    assert contract['purpose'] == dialog.inst_input.toPlainText()
    with patch('gui.docks.unified_research.components.template_editor.QMessageBox.information'):
        dialog._save_current()
    saved = dialog.pm.save_analysis_templates.call_args.args[0][0]
    assert saved['limits']['num_ctx'] == 4096
    assert saved['limits']['chunk_num_predict'] == 111 and saved['limits']['custom_limit'] == 99
    assert saved['chunk_prompt_key'] == 'Plugin Chunk Prompt'
    assert saved['graph_contract']['min_proposition_nodes'] == 2
    assert dialog.modes.saved_template_spec(saved).graph_contract['evidence_selection'] == expected


def test_clearing_goal_clears_saved_contract_instructions_instead_of_using_old_goal(dialog):
    template = dict(id='goal', title='Goal', instructions='Old purpose',
                    node_types=['entity.claim', 'entity.quote'], relation_types=['relation.supports'],
                    graph_contract={'purpose': 'Old purpose', 'custom_instructions': 'Old purpose'})
    dialog.templates = [template]
    dialog._load_template_list()
    dialog._on_template_selected(dialog.list_widget.item(0))
    dialog.inst_input.clear()
    contract = dialog._selection_contract()
    assert contract['purpose'] == contract['custom_instructions'] == ''


@pytest.mark.parametrize('groups', [[{'artifact_types': [], 'match': 'all', 'scope': 'selection'}],
                                   [{'artifact_types': ['sentence'], 'match': 'invented', 'scope': 'selection'}],
                                   [{'artifact_types': 42, 'match': 'any', 'scope': 'selection'}], ['invalid']])
def test_invalid_saved_groups_remain_visible_until_explicitly_corrected_or_removed(dialog, groups):
    editor = dialog.prerequisites
    editor.load({'required_stages': [], 'artifact_requirements': groups})
    assert editor.groups.rowCount() == 1
    assert not dialog.btn_save.isEnabled()
    with pytest.raises(ValueError):
        editor.value()
    editor.remove_group()
    assert editor.value()['artifact_requirements'] == []
    assert dialog.btn_save.isEnabled()


def test_disabled_processing_pass_cannot_be_selected_and_invalid_saved_cap_needs_explicit_replacement(dialog):
    editor = dialog.prerequisites
    editor.load({'required_stages': ['figures'], 'artifact_requirements': []})
    with pytest.raises(ValueError, match='Unavailable prerequisite'):
        editor.value()
    check(editor.stages, 'figures', False)
    with pytest.raises(AssertionError):
        check(editor.stages, 'figures')
    dialog.limits_editor.load({'graph_contract': {'evidence_selection': {'max_quotes': 999}}})
    dialog._update_contract_preview()
    assert not dialog.btn_save.isEnabled()
    dialog.max_analysis_quotes.setValue(2)
    assert dialog.btn_save.isEnabled()


def test_editor_actions_are_registered_and_catalog_connections_are_released(dialog):
    specs = {spec.action_id for spec in build_builtin_key_specs()}
    for name in ('add_group', 'remove_group'):
        identity = 'analysis.template.' + name
        assert identity in specs
        assert dialog.ctx.action_registry.get(identity) is not None
    dialog.prerequisites.shutdown()
    snapshot = list(dialog.prerequisites.types.model.choices)
    dialog.ctx.artifact_service.register_artifact_type('plugin.after_close', {})
    assert dialog.prerequisites.types.model.choices == snapshot


def test_builder_separates_legacy_controls_and_screenshot_is_readable(dialog):
    assert dialog.options_tabs.tabText(1) == 'Required intelligence'
    assert dialog.options_tabs.tabText(2) == 'Legacy workflows'
    dialog.options_tabs.setCurrentIndex(1)
    dialog.show()
    APP.processEvents()
    assert not dialog.quote_words.isVisible()
    assert dialog.prerequisites.stages.view.isVisible()
    viewport = dialog.options_tabs.widget(1).viewport()
    add = next(button for button in dialog.prerequisites.findChildren(QPushButton) if button.text() == 'Add group')
    assert viewport.rect().contains(viewport.mapFromGlobal(add.mapToGlobal(add.rect().center())))
    assert dialog.grab().save('/tmp/phase8-prerequisites-editor.png')
