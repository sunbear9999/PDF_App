"""Scratchpad dock: saved with the project, reopened with its dock, live app appends."""
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QDockWidget, QMainWindow, QWidget

from core.services.scratchpad_service import ScratchpadService
from gui.docks.scratchpad_dock import ScratchpadWidget
from tests.services.intelligence.vector_fakes import Project


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


@pytest.fixture
def toplevel_watch(monkeypatch):
    shown = []
    original = QWidget.setVisible

    def patched(self, visible):
        if visible and self.isWindow() and self.parent() is None and not isinstance(self, QMainWindow):
            shown.append(type(self).__name__)
        return original(self, visible)

    monkeypatch.setattr(QWidget, "setVisible", patched)
    return shown


class Bus(QObject):
    gui_action_requested = Signal(object, object)
    project_loaded = Signal(object, object)
    project_clearing_started = Signal(object, object)
    status_message_requested = Signal(str, int)


def _wait(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while not predicate() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return predicate()


def _dock(window, ctx, name="ScratchDock_1"):
    dock = QDockWidget("Scratchpad", window)
    dock.setObjectName(name)
    widget = ScratchpadWidget(ctx, dock)
    dock.setWidget(widget)
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    dock.show()
    return widget


def test_typing_is_saved_and_the_dock_reopens_its_pad(app, toplevel_watch):
    pm, bus = Project(), Bus()
    service = ScratchpadService(pm, bus)
    ctx = SimpleNamespace(scratchpad_service=service, bus=bus)
    window = QMainWindow()
    window.show()
    widget = _dock(window, ctx)
    widget.autosave.setInterval(10)
    widget.editor.setPlainText("Ask the archivist about 1868 treaty minutes")
    assert _wait(lambda: service.pad_for_dock("ScratchDock_1") is not None)
    pad = service.pad_for_dock("ScratchDock_1")
    assert pad["text"].startswith("Ask the archivist")
    widget.shutdown()

    reopened = _dock(window, ctx)                       # same dock name, e.g. after restart
    assert _wait(lambda: reopened.pad_id == pad["id"])
    assert reopened.editor.toPlainText() == pad["text"]
    reopened.shutdown()
    window.close()
    assert toplevel_watch == []


def test_app_appends_arrive_live_without_moving_the_cursor_or_losing_typing(app):
    pm, bus = Project(), Bus()
    service = ScratchpadService(pm, bus)
    ctx = SimpleNamespace(scratchpad_service=service, bus=bus)
    window = QMainWindow()
    window.show()
    added = service.append_unique("to_find", ["☐ Smith (2019). Turnout."], ["turnout"], title="To find")
    widget = _dock(window, ctx)
    widget.autosave.setInterval(10)
    widget.open_pad(added["pad_id"])
    assert _wait(lambda: widget.pad_id == added["pad_id"] and "Smith" in widget.editor.toPlainText())
    cursor = widget.editor.textCursor()
    cursor.setPosition(0)
    widget.editor.setTextCursor(cursor)
    widget.editor.insertPlainText("Priority: ")
    service.append_unique("to_find", ["☐ Doe (2001). Weather."], ["weather"])
    assert _wait(lambda: "Doe (2001)" in widget.editor.toPlainText())
    assert widget.editor.textCursor().position() == len("Priority: ")
    assert _wait(lambda: service.get_pad(added["pad_id"])["text"].startswith("Priority: ☐ Smith"))
    assert "Doe (2001)" in service.get_pad(added["pad_id"])["text"]
    widget.shutdown()
    window.close()


def test_closing_the_dock_keeps_what_was_typed_last(app):
    """The autosave waits a moment; a dock closed before that still saves."""
    from gui.managers.dock_manager import DockDefinition, DockManager
    pm, bus = Project(), Bus()
    service = ScratchpadService(pm, bus)
    ctx = SimpleNamespace(scratchpad_service=service, bus=bus)

    def make(window):
        dock = QDockWidget("Scratchpad", window)
        dock.setWidget(ScratchpadWidget(ctx, dock))
        return dock

    window = QMainWindow()
    window.show()
    manager = DockManager(window)
    manager.register(DockDefinition("scratchpads", "ScratchDock", "Scratchpad", Qt.DockWidgetArea.RightDockWidgetArea, False, make))
    dock = manager.spawn("scratchpads")
    dock.widget().autosave.setInterval(60_000)
    dock.widget().editor.setPlainText("typed just before closing")
    dock.close()
    QApplication.processEvents()
    assert "typed just before closing" in str(service.pad_for_dock("ScratchDock_1"))
    window.close()
