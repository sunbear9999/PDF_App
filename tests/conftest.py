import gc
import os
import re
import tempfile
from pathlib import Path

import pytest

# Before any app import: tests never read or write the owner's real ~/.papyrus_data.
_DATA_DIR = tempfile.TemporaryDirectory(prefix="papyrus-test-data-", ignore_cleanup_errors=True)
os.environ["PAPYRUS_DATA_DIR"] = _DATA_DIR.name

# The evaluation tools and benchmarks stay on the owner's computer (their data quotes copyrighted
# sources), so in a clone from GitHub the tests of those tools are left out.
_HERE = Path(__file__).parent
_LOCAL_ONLY = [name for name, folder in (("tools", _HERE.parent / "tools"), (r"tests\.benchmarks", _HERE / "benchmarks"))
               if not folder.is_dir()]
collect_ignore = [str(path) for path in _HERE.rglob("test_*.py") if _LOCAL_ONLY and re.search(
    rf"^\s*(from|import) ({'|'.join(_LOCAL_ONLY)})\b", path.read_text(encoding="utf-8"), re.M)]

from core.registries.ai_widget_definitions import register_builtin_widgets
from core.registries.ai_widget_registry import AIWidgetRegistry


@pytest.fixture(scope="session", autouse=True)
def register_builtin_widget_definitions():
    """Mirror the application's built-in widget bootstrap for every test run."""
    register_builtin_widgets(AIWidgetRegistry.get_instance(), None)


@pytest.fixture(scope="session", autouse=True)
def isolated_qsettings(tmp_path_factory):
    """Tests never read or write the owner's real preferences (~/.config/PDFMultitool).

    A choice made in the running app (e.g. merge suggestions "By meaning") once leaked
    into GUI tests and changed what they saw."""
    from PySide6.QtCore import QSettings
    folder = str(tmp_path_factory.mktemp("qsettings"))
    for fmt in (QSettings.Format.NativeFormat, QSettings.Format.IniFormat):
        QSettings.setPath(fmt, QSettings.Scope.UserScope, folder)
    yield folder


@pytest.fixture(autouse=True)
def release_unreachable_qt_objects():
    """Free each test's garbage at a safe point.

    Tests build parentless widgets held only by mock/closure cycles (e.g. the
    tutorial-engine tests). Left to the cyclic collector, they are destroyed
    whenever it next runs — which can be inside a later test's
    ``processEvents()``, while Qt is delivering events to them, and segfaults
    the whole run.
    """
    yield
    gc.collect(1)  # a test's own garbage is young; full collections cost 6x


@pytest.fixture
def file_server():
    """A local web server whose files can stall, break off or be altered (core/selfcheck_server.py)."""
    from core.selfcheck_server import FileServer
    server = FileServer()
    yield server
    server.close()
