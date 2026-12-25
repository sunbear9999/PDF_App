"""Shared compiler preview, legacy preservation and worker-backed dispatch."""
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import pytest

from PySide6.QtCore import Qt, QCoreApplication, QEvent

from core.db.intelligence_db import IntelligenceDB
from core.ontology.registry import EntityBlueprint, OntologyRegistry
from core.registries.analysis_mode_registry import AnalysisModeRegistry, AnalysisModeSpec
from core.registries.blueprint_registry import build_default_blueprint_registry
from core.services.intelligence.analysis_contract_compiler import AnalysisContractCompiler
from core.services.intelligence.analysis_mode_service import AnalysisModeService
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.docks.unified_research.components.template_editor import TemplateEditorDialog
from tests.gui.components.test_intelligence_browsing_gui import APP, wait_for


@pytest.fixture(autouse=True)
def isolated_registry_contents(monkeypatch):
    registry = OntologyRegistry()
    monkeypatch.setattr(registry, 'entities', dict(registry.entities))
    monkeypatch.setattr(registry, 'relations', dict(registry.relations))


def context(templates=()):
    pm = SimpleNamespace(get_analysis_templates=lambda: list(templates), save_analysis_templates=MagicMock())
    ontology = OntologyRegistry()
    modes = AnalysisModeRegistry(AnalysisContractCompiler(ontology))
    return SimpleNamespace(project_manager=pm, analysis_mode_registry=modes)


def test_editor_uses_live_plugin_types_and_reports_invalid_endpoints_before_saving():
    ctx = context()
    ctx.analysis_mode_registry.compiler.ontology.register_entity(EntityBlueprint(
        type_key='entity.plugin_concept', display_name='Plugin concept', description='Contributed type'))
    dialog = TemplateEditorDialog(ctx)
    try:
        ids = [dialog.node_type_list.item(i).data(Qt.ItemDataRole.UserRole)
               for i in range(dialog.node_type_list.count())]
        assert 'entity.plugin_concept' in ids
        dialog._set_checked_types(dialog.node_type_list, {'entity.claim', 'entity.quote'})
        dialog._set_checked_types(dialog.relation_type_list, {'relation.reasons'})
        assert not dialog.btn_save.isEnabled()
        assert 'compatible endpoints' in dialog.validation_label.text()
        dialog.title_input.setText('Invalid mode')
        dialog._save_current()
        ctx.project_manager.save_analysis_templates.assert_not_called()
        dialog._set_checked_types(dialog.relation_type_list, {'relation.supports'})
        assert dialog.btn_save.isEnabled()
        assert 'Need any of: argument unit' in dialog.validation_label.text()
        dialog.show()
        APP.processEvents()
        assert dialog.grab().save('/tmp/phase8-template-compiler.png')
    finally:
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        APP.processEvents()


def test_editing_preserves_explicit_requirements_and_numeric_contract_limits():
    template = {'id': 'custom', 'title': 'Focused quotes', 'instructions': 'Inspect a focused argument.',
                'node_types': ['entity.claim', 'entity.quote'], 'relation_types': ['relation.supports'],
                'required_stages': ['sections', 'claims'],
                'artifact_requirements': [{'artifact_types': ['sentence', 'argument_unit'],
                                           'match': 'all', 'scope': 'each_source'}],
                'graph_contract': {'min_proposition_nodes': 3, 'min_evidence_nodes': 2}}
    ctx = context([template])
    dialog = TemplateEditorDialog(ctx)
    try:
        dialog._on_template_selected(dialog.list_widget.item(0))
        assert 'Need all of: sentence, argument unit, in each selected source.' in dialog.validation_label.text()
        with patch('gui.docks.unified_research.components.template_editor.QMessageBox.information'):
            dialog._save_current()
        saved = ctx.project_manager.save_analysis_templates.call_args.args[0][0]
        assert saved['artifact_requirements'] == template['artifact_requirements']
        assert saved['required_stages'] == template['required_stages']
        assert saved['graph_contract']['min_proposition_nodes'] == 3
        assert saved['graph_contract']['node_type_map']['evidence'] == 'entity.quote'
    finally:
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        APP.processEvents()


def test_dispatch_readiness_and_database_work_run_off_qt_thread():
    pm = SimpleNamespace(_conn=sqlite3.connect(':memory:', check_same_thread=False),
                         db_lock=threading.RLock(), list_sources=lambda **_: [{'id': 's1'}])
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    modes = AnalysisModeRegistry()
    modes.register(AnalysisModeSpec('test', 'Test', '', required_artifact_types=['sentence']))
    threads = []
    service = AnalysisModeService(modes, build_default_blueprint_registry(), pm)
    original = service.prerequisites.check
    def checked(*args, **kwargs):
        threads.append(threading.get_ident())
        return original(*args, **kwargs)
    service.prerequisites.check = checked
    runner = ArtifactTaskRunner(SimpleNamespace(analysis_mode_service=service), service_name='analysis_mode_service')
    try:
        assert runner.start('run', mode_id='test', params={'source_id': 's1'})
        wait_for(lambda: not runner.busy)
        assert runner.result['status'] == 'not_ready'
        assert 'Need any of: sentence' in runner.result['message']
        assert threads and all(identity != threading.get_ident() for identity in threads)
    finally:
        runner.shutdown()
        wait_for(lambda: not runner.busy)
        pm._conn.close()


def test_missing_legacy_types_stay_visible_and_need_explicit_correction():
    template = {'id': 'legacy', 'title': 'Legacy', 'node_types': ['entity.claim', 'entity.missing'],
                'relation_types': ['relation.part_of']}
    dialog = TemplateEditorDialog(context([template]))
    try:
        dialog._on_template_selected(dialog.list_widget.item(0))
        assert 'entity.missing' in dialog._checked_types(dialog.node_type_list)
        assert 'Unknown graph node' in dialog.validation_label.text()
        assert not dialog.btn_save.isEnabled()
        dialog._set_checked_types(dialog.node_type_list, {'entity.claim', 'entity.quote'})
        assert dialog.btn_save.isEnabled()
    finally:
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        APP.processEvents()
