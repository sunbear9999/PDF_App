"""To-do dock: lists, quick add, ticking, groups, Now view pills, focus, drag targets, Show/Undo toasts."""
import threading
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget

from core.services.notifications import NotificationService
from core.services.todo import TodoService
from gui.components.todo_add import SHOW, UNDO, add_to_todo, install_todo_actions
from gui.docks.todo.todo_dock import TodoWidget
from gui.docks.todo.todo_model import ROLE_DATA, ROLE_FLAT, ROLE_KIND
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
    todo_changed = Signal(object, object)
    source_switched = Signal(object, object)
    project_loaded = Signal(object, object)
    project_clearing_started = Signal(object, object)
    notification_requested = Signal(object)


def _wait(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while not predicate() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return predicate()


class Docks:
    def __init__(self, widget):
        self.widget = widget

    def spawn(self, _dock_id):
        return SimpleNamespace(widget=lambda: self.widget)


@pytest.fixture
def dock(app, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    pm = Project()
    pm._conn.execute("PRAGMA foreign_keys = ON")
    bus = Bus()
    notes = NotificationService(bus, persist=False)
    notes.presenter_ready()
    ctx = SimpleNamespace(todo_service=TodoService(pm, bus), notification_service=notes, bus=bus)
    install_todo_actions(ctx)
    window = QMainWindow()
    widget = TodoWidget(ctx, window)
    window.setCentralWidget(widget)
    ctx.dock_manager = Docks(widget)
    window.show()
    toasts = []
    bus.notification_requested.connect(toasts.append)
    assert _wait(lambda: widget.list_id)
    yield SimpleNamespace(widget=widget, ctx=ctx, window=window, toasts=toasts, service=ctx.todo_service)
    widget.shutdown()
    window.close()


def _rows(widget):
    return [(i.data(ROLE_KIND), i.data()) for i in widget._iter_indexes()]


def test_quick_add_tick_and_done_fold(dock, toplevel_watch):
    widget = dock.widget
    assert widget.header.list_combo.currentText() == "Research"
    widget.quick.setText("Formulate the research question")
    widget.quick.returnPressed.emit()
    assert _wait(lambda: ("item", "Formulate the research question") in _rows(widget))
    item_id = dock.service.tree()["items"][0]["item_id"]
    widget.toggle_item(item_id)
    assert _wait(lambda: ("fold", "Done (1)") in _rows(widget))
    widget.set_hide_done(True)
    assert ("fold", "Done (1)") not in _rows(widget)
    widget.set_hide_done(False)
    assert toplevel_watch == []


def test_empty_groups_stay_hidden_and_show_reveals_an_added_item(dock):
    widget = dock.widget
    assert not [r for r in _rows(widget) if r[0] == "group"]
    add_to_todo(dock.ctx, {"title": "Investigate: Ada", "kind": "entity", "link": {"ref": "PERSON|ada"}})
    assert _wait(lambda: ("group", "Entities to investigate") in _rows(widget))
    toast = next(t for t in dock.toasts if t.message.startswith("Added under Entities to investigate"))
    assert toast.action.action_id == SHOW and toast.extra_actions[0].action_id == UNDO
    widget.view_widget.clearSelection()
    dock.ctx.notification_service.run_action(toast.action)
    assert _wait(lambda: widget.selected_ids() == [toast.action.payload["item_id"]])
    dock.ctx.notification_service.run_action(toast.extra_actions[0])        # Undo, off Qt
    assert _wait(lambda: dock.service.tree()["items"] == [])


def test_show_switches_to_the_list_an_item_was_routed_to(dock):
    service, widget = dock.service, dock.widget
    research = service.active_list_id()
    chapter = service.create_list("Chapter 3")["list_id"]
    service.update_list_settings(research, routes={"entities_to_investigate": {"list_id": chapter}})
    add_to_todo(dock.ctx, {"title": "Investigate: Ada", "kind": "entity", "link": {"ref": "PERSON|ada"}})
    assert _wait(lambda: any("in “Chapter 3”" in t.message for t in dock.toasts))
    toast = next(t for t in dock.toasts if "in “Chapter 3”" in t.message)
    dock.ctx.notification_service.run_action(toast.action)
    assert _wait(lambda: widget.list_id == chapter and widget.selected_ids() == [toast.action.payload["item_id"]])


def test_now_view_is_flat_with_group_pills(dock):
    service, widget = dock.service, dock.widget
    claim = service.add({"title": "Find counter-evidence", "kind": "claim", "link": {"ref": "c1"}})
    service.set_status([claim["item_id"]], "ongoing")
    widget.set_view("now")
    assert _wait(lambda: [i.data() for i in widget._iter_indexes()] == ["Find counter-evidence"])
    index = next(widget._iter_indexes())
    assert index.data(ROLE_FLAT) and index.data(ROLE_DATA)["group_title"] == "Evidence to find"


def test_focus_shows_only_the_subtree(dock):
    service, widget = dock.service, dock.widget
    parent = service.add({"title": "Find info on X", "steps": ["search", "read"]})
    service.create_item("Other")
    assert _wait(lambda: ("item", "Other") in _rows(widget))
    widget._select([parent["item_id"]])
    widget.focus_selected()
    assert [r[1] for r in _rows(widget)] == ["Find info on X", "search", "read"]
    assert widget.header.crumb.isVisibleTo(widget)
    widget.unfocus()
    assert ("item", "Other") in _rows(widget)


def test_dropping_on_a_group_moves_the_item_there(dock):
    service, widget = dock.service, dock.widget
    group = service.create_group(service.active_list_id(), "Chapter 1")
    service.update_list_settings(service.active_list_id(), hide_empty_groups=False)
    item = service.create_item("Draft intro")
    assert _wait(lambda: ("group", "Chapter 1") in _rows(widget))
    header = next(i for i in widget._iter_indexes() if i.data(ROLE_KIND) == "group")
    target = widget.model.drop_target({"kind": "item", "id": item["item_id"]}, -1, header)
    widget._move_requested(target)
    assert _wait(lambda: service.get_item(item["item_id"])["group_id"] == group["group_id"])


def test_toast_shows_both_buttons(app):
    from core.services.notifications import Notification, NotificationAction
    from gui.components.toast_manager import ToastNotification
    window = QMainWindow()
    clicked = []
    toast = ToastNotification(Notification("Added.", action=NotificationAction("Show", "a"),
                                           extra_actions=(NotificationAction("Undo", "b"),)), {}, window,
                              on_action=lambda n, a=None: clicked.append((a or n.action).action_id))
    assert [b.text() for b in [toast.action_button] + toast.extra_buttons] == ["Show", "Undo"]
    toast.extra_buttons[0].click()
    assert clicked == ["b"]
    window.close()


def test_writes_run_in_order_even_when_clicked_quickly(dock):
    service, widget = dock.service, dock.widget
    ids = [service.create_item(f"Step {n}")["item_id"] for n in range(3)]
    assert _wait(lambda: len([r for r in _rows(widget) if r[0] == "item"]) == 3)
    for item_id in ids:                       # three quick ticks: none may be dropped
        widget.set_status([item_id], "done")
    assert _wait(lambda: all(service.get_item(i)["status"] == "done" for i in ids))
    assert threading.current_thread() is threading.main_thread()
