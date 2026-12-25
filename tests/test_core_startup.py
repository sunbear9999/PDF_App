"""Exercise the real composition root without external models or plugins."""
import os
from pathlib import Path
import subprocess
import sys
import textwrap


STARTUP_SCRIPT = textwrap.dedent('''
        import os
        import sys
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        from core.db.document_db import DocumentDB
        from core.papyrus_core import PapyrusCore
        from gui.app_context import AppContext

        app = QApplication([])
        observed = []
        ensure_defaults = DocumentDB.ensure_default_templates

        def isolated_templates(db):
            db.manager.templates_path = os.path.join(sys.argv[1], "analysis_templates.json")
            ensure_defaults(db)

        def check_services(core):
            assert core.analysis_mode_service.prerequisites.source_intelligence_service is core.source_intelligence_service
            assert core.model_readiness_service.setup is core.ai_setup_service
            assert core.model_role_service.ai_setup_service is core.ai_setup_service
            observed.append(core)

        with patch('core.llm_manager.OllamaProvider._start_server'), \\
             patch('core.papyrus_core.AISetupService.startup_check'), \\
             patch('core.papyrus_core.load_plugins', side_effect=check_services), \\
             patch.object(DocumentDB, 'ensure_default_templates', isolated_templates):
            core = PapyrusCore(sys.argv[1])
            context = AppContext.from_core(core)
            assert observed == [core]
            assert context.analysis_mode_service is core.analysis_mode_service
            assert context.source_intelligence_service is core.source_intelligence_service
            assert context.model_readiness_service is core.model_readiness_service
    ''')


def test_core_startup_injects_initialized_intelligence_services(tmp_path):
    environment = {**os.environ, 'QT_QPA_PLATFORM': 'offscreen',
                   'XDG_DATA_HOME': str(tmp_path / 'data')}
    result = subprocess.run(
        [sys.executable, '-c', STARTUP_SCRIPT, str(tmp_path)],
        cwd=Path(__file__).resolve().parents[1], env=environment,
        capture_output=True, text=True, timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr
