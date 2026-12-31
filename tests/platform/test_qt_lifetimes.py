"""Nothing may call a window that is gone: "Internal C++ object already deleted" (gui/rules.md 2.14)."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QDockWidget, QLabel, QMainWindow, QWidget

from core.events.event_bus import EventBus

APP = QApplication.instance() or QApplication([])
ROOT = Path(__file__).resolve().parents[2]
LIVES_ON = re.compile(r"(^|[._])(bus|service|services|registry|engine|jobs|scheduler|theme_manager|tm|capabilities|installer|"
                      r"plugin_manager|project_manager|pm)\.\w+$|EventBus\.get_instance\(\)\.\w+$")
CHECKED_BY_HAND = {"gui/components/dialogs/source_metrics_dialog.py"}      # disconnects itself and asks whether its window lives
BUS_SIGNALS = {name for name, value in vars(EventBus).items() if isinstance(value, Signal)}


def _trees(*folders):
    for folder in folders:
        for path in sorted((ROOT / folder).rglob("*.py")):
            yield path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def _loose_slot(node: ast.AST, nested: set[str]) -> bool:
    """A slot Qt cannot connect to an object: it stays when the widget goes."""
    return (isinstance(node, ast.Lambda) or isinstance(node, ast.Name) and node.id in nested
            or isinstance(node, ast.Call) and ast.unparse(node.func).endswith("partial"))


def _loose_connections(tree: ast.AST) -> set[int]:
    found = set()
    for function in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        nested = {n.name for n in ast.walk(function) if isinstance(n, ast.FunctionDef) and n is not function}
        for node in ast.walk(function):
            if isinstance(node, ast.Tuple) and any(isinstance(e, ast.Constant) and e.value in BUS_SIGNALS for e in node.elts) \
                    and any(_loose_slot(e, nested) for e in node.elts):
                found.add(node.lineno)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "connect" and node.args \
                    and LIVES_ON.search(ast.unparse(node.func.value)) and _loose_slot(node.args[0], nested):
                found.add(node.lineno)
    return found


def test_the_check_sees_the_mistakes():
    code = """
def f(self):
    self.bus.plugin_loaded.connect(lambda *_: self.x())
    for name, slot in (("intelligence_state_changed", lambda *_: self.timer.start()),): pass
    self.ctx.bus.plugin_loaded.connect(self.x)
    self.button.clicked.connect(lambda: self.x())
"""
    assert _loose_connections(ast.parse(code)) == {3, 4}


def test_no_lambda_waits_on_something_that_outlives_its_widget():
    found = [f"{name}:{line}" for name, tree in _trees("gui", "plugins") if name not in CHECKED_BY_HAND
             for line in sorted(_loose_connections(tree))]
    assert found == [], "connect a method instead"


def test_every_delayed_call_has_an_owner():
    found = [f"{name}:{node.lineno}" for name, tree in _trees("gui", "core", "plugins") for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "singleShot"
             and len(node.args) < 3]
    assert found == [], "QTimer.singleShot(ms, owner, callback)"


class _Bus(QObject):
    gui_action_requested = Signal(object, object)
    source_switched = Signal(object, object)
    intelligence_state_changed = Signal(object, object)
    project_clearing_started = Signal(object, object)
    plugin_loaded = Signal(str)
    plugin_unloaded = Signal(str)


@pytest.fixture
def raised(monkeypatch):
    errors = []
    monkeypatch.setattr("sys.excepthook", lambda _type, value, _trace: errors.append(str(value)))
    return errors


def test_the_page_panel_hears_nothing_after_it_is_deleted(raised):
    from gui.components.reading_page_panel import ReadingPagePanel
    bus = _Bus()
    holder = QWidget()
    panel = ReadingPagePanel(SimpleNamespace(bus=bus), holder)
    bus.intelligence_state_changed.emit(None, None)
    assert panel.change_timer.isActive()
    shiboken6.delete(holder)                            # without shutdown(), as Qt does it
    bus.intelligence_state_changed.emit(None, None)
    assert raised == []


def test_a_closing_dock_saves_and_stops_its_content():
    from gui.managers.dock_manager import DockDefinition, DockManager

    class Inner(QLabel):
        ended = 0

        def shutdown(self):
            Inner.ended += 1
            raise RuntimeError("a failing clean-up does not keep the dock open")

    def make(window):
        dock = QDockWidget("Test", window)
        dock.setWidget(Inner("x"))
        return dock

    window = QMainWindow()
    window.show()
    manager = DockManager(window)
    manager.register(DockDefinition("test", "Test", "Test", Qt.DockWidgetArea.RightDockWidgetArea, True, make))
    dock = manager.spawn("test")
    dock.close()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert Inner.ended == 1 and not shiboken6.isValid(dock)
    window.close()


def test_a_late_call_is_logged_with_its_place_and_shows_no_message(capsys, monkeypatch):
    import main
    monkeypatch.setattr(main, "_error_box", lambda *_: pytest.fail("the user should not see this"))
    label = QLabel()
    shiboken6.delete(label)
    try:
        label.text()
    except RuntimeError as exc:
        main.global_exception_handler(type(exc), exc, exc.__traceback__)
    assert "test_qt_lifetimes.py" in capsys.readouterr().err
