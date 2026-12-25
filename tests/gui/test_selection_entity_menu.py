"""Context menu and hover for a selection that is, or is not yet, an entity."""
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from gui.components.selection_entity_actions import CHECKING, SelectionEntityActions

TYPES = [{"id": "ORG", "label": "Organisation"}, {"id": "UNKNOWN", "label": "Untyped name"}]
CROW = {"artifact_id": "entity:crow", "name": "Crow Tribe", "entity_type": "ORG", "type_label": "Organisation",
        "mentions": 12, "sources": 3, "aliases": []}


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


class FakeService:
    manages_project_locks = True

    def __init__(self, entities):
        self.db = SimpleNamespace(_conn=object())
        self.project_manager = SimpleNamespace(db_lock=None)
        self.entities, self.declared = entities, []

    def lookup_selection(self, text, path=""):
        time.sleep(0.05)              # still running when the menu opens
        return {"name": text, "source_id": path, "entities": self.entities, "declared": None, "problem": "",
                "types": TYPES}

    def declare_entity(self, name, entity_type, path=""):
        self.declared.append((name, entity_type, path))
        return {"name": name, "type_label": "Organisation", "sources": 2, "queued": 2}


def _wait(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while not predicate() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return predicate()


def _actions(app, service, text="Crow Tribe"):
    revealed, dialogs, messages = [], [], []
    dock_widget = SimpleNamespace(reveal_entity=lambda *args: revealed.append(args))
    ctx = SimpleNamespace(
        user_entity_service=service,
        dock_manager=SimpleNamespace(spawn=lambda dock_id: SimpleNamespace(widget=lambda: dock_widget)),
        dialog_manager=SimpleNamespace(show=lambda cls, key=None, singleton=False, factory=None: dialogs.append(factory())),
        bus=SimpleNamespace(status_message_requested=SimpleNamespace(emit=lambda message, _ms: messages.append(message))))
    owner = QWidget()
    return owner, SelectionEntityActions(ctx, owner, lambda: text, lambda: "/docs/a.pdf"), revealed, dialogs, messages


def test_an_open_menu_fills_in_the_entity_and_opens_it_in_intelligence(app):
    owner, actions, revealed, _dialogs, _messages = _actions(app, FakeService([CROW]))
    menu = QMenu(owner)
    actions.add_to_menu(menu)
    assert CHECKING in [a.text() for a in menu.actions()]
    menu.popup(QPoint(0, 0))
    assert _wait(lambda: any("Crow Tribe (Organisation)" in a.text() for a in menu.actions()))
    assert CHECKING not in [a.text() for a in menu.actions()]
    next(a for a in menu.actions() if "open in Intelligence" in a.text()).trigger()
    assert revealed == [("entity:crow", "Crow Tribe")]
    assert "12 mentions in 3 sources" in actions.tooltip()
    menu.close()
    actions.shutdown()


def test_a_new_name_can_be_saved_from_the_menu(app):
    service = FakeService([])
    owner, actions, _revealed, dialogs, messages = _actions(app, service)
    actions.lookup()
    assert _wait(lambda: actions.tooltip() != "")
    assert "Not an entity yet" in actions.tooltip()
    menu = QMenu(owner)
    actions.add_to_menu(menu)
    next(a for a in menu.actions() if a.text() == "Save as entity…").trigger()
    dialog = dialogs[0]
    dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("ORG"))
    dialog._save()
    assert _wait(lambda: service.declared)
    assert service.declared == [("Crow Tribe", "ORG", "/docs/a.pdf")]
    assert _wait(lambda: messages) and "found in 2 sources" in messages[0]
    actions.shutdown()


def test_a_passage_is_not_offered_as_an_entity(app):
    owner, actions, *_ = _actions(app, FakeService([]), text="word " * 60)
    menu = QMenu(owner)
    actions.add_to_menu(menu)
    assert [a.text() for a in menu.actions() if a.text()] == ["Select a shorter name to save it as an entity."]
    actions.shutdown()


class FakeFocus:
    manages_project_locks = True

    def __init__(self):
        self.db = SimpleNamespace(_conn=object())
        self.project_manager = SimpleNamespace(db_lock=None)
        self.calls = []

    def set_entity_focus(self, artifact_id, focused=True):
        self.calls.append(("entity", artifact_id, focused))
        return {"artifact_id": artifact_id, "focused": focused, "label": "Crow Tribe"}

    def set_concept_focus(self, text, threshold=None):
        self.calls.append(("concept", text))
        return {"rule_id": "focus:1", "label": text}


def test_the_menu_stars_an_entity_or_saves_words_as_a_research_concept(app):
    for entities, expected in (([CROW], ("entity", "entity:crow", True)), ([], ("concept", "voter turnout"))):
        focus = FakeFocus()
        owner, actions, _revealed, _dialogs, messages = _actions(
            app, FakeService(entities), text="Crow Tribe" if entities else "voter turnout")
        actions.ctx.research_focus_service = focus
        actions.lookup()
        assert _wait(lambda: actions._result is not None)
        menu = QMenu(owner)
        actions.add_to_menu(menu)
        star = next(a for a in menu.actions() if a.text().startswith("Mark as research focus"))
        assert star.isEnabled()
        star.trigger()
        assert _wait(lambda: focus.calls) and focus.calls == [expected]
        assert _wait(lambda: messages) and "research focus" in messages[-1]
        actions.shutdown()
