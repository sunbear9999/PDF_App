"""The Help Center window: contents, search, folded detail, live requirements and links that cannot do harm."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtWidgets import QApplication

from core.events.domains.help_events import HelpIntent
from core.help.categories import CATEGORIES
from core.help.content_loader import load_builtin_topics
from core.help.help_registry import HelpRegistry
from core.help.models import HelpTopic
from core.help.walkthrough_loader import WALKTHROUGHS_DIR
from core.help.walkthrough_registry import WalkthroughRegistry
from gui.help import help_links
from gui.help.help_center_dialog import HelpCenterDialog
from tests import capability_helpers as setups


class _Bus(QObject):
    help_action_requested = Signal(object, object)
    theme_changed = Signal(object, object)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app):
    topics, walkthroughs = HelpRegistry(), WalkthroughRegistry()
    load_builtin_topics(topics)
    walkthroughs.load_folder(WALKTHROUGHS_DIR)
    service = setups.capability_service(setups.NONE)
    ctx = SimpleNamespace(bus=_Bus(), theme_manager=None, capability_service=service,
                          help_service=SimpleNamespace(help_registry=topics, walkthroughs=walkthroughs))
    dialog = HelpCenterDialog(ctx)
    dialog.sent = []
    ctx.bus.help_action_requested.connect(lambda intent, payload: dialog.sent.append((intent, payload)))
    yield dialog
    dialog.close()
    dialog.deleteLater()


def _text(window) -> str:
    return window.page.body.toPlainText()


def _click(window, address: str) -> None:
    window.page.body.anchorClicked.emit(QUrl(address))


def test_all_categories_and_only_the_first_is_open(window):
    tree = window._topic_list
    tops = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
    assert tuple(top.text(0) for top in tops) == CATEGORIES
    assert [top.isExpanded() for top in tops] == [True] + [False] * (len(CATEGORIES) - 1)
    assert window.page.topic is not None and _text(window)


def test_every_page_can_be_drawn_without_leftover_marks(window):
    for topic in window._get_registry().all_topics():
        window.show_topic(topic.id)
        window.page._open = True
        window.page.refresh()
        text = _text(window)
        assert "{ui:" not in text and "{icon:" not in text and "<!--" not in text and "**" not in text, topic.id


def test_more_detail_opens_on_request(window):
    topic = next(t for t in window._get_registry().listed() if "<!-- more -->" in t.body)
    window.show_topic(topic.id)
    short = _text(window)
    _click(window, "more:toggle")
    assert len(_text(window)) > len(short) and "Hide detail" in _text(window)
    _click(window, "more:toggle")
    assert _text(window) == short


def test_search_lists_pages_and_clearing_it_returns_to_the_contents(window):
    window._search_bar.setText("read aloud")
    window._run_search()
    first = window._topic_list.topLevelItem(0)
    assert first.data(0, Qt.ItemDataRole.UserRole) == window.page.topic.id == "core.tts.overview"
    window._search_bar.setText("qqqqzzzz")
    window._run_search()
    assert window._topic_list.topLevelItemCount() == 0 and "Nothing found" in window._list_label.text()
    window._search_bar.clear()
    window._run_search()
    assert window._topic_list.topLevelItemCount() == len(CATEGORIES) and window.page.topic.id == "core.tts.overview"


def test_requirements_follow_what_is_installed(window):
    window.show_topic("core.tts.overview")
    assert "On this computer" in _text(window) and "Piper" in _text(window) and "ready" not in _text(window)
    setups.install(window._ctx.capability_service, setups.EVERYTHING)
    QApplication.processEvents()
    assert "ready" in _text(window)


def test_links_do_only_what_they_name(window, monkeypatch):
    opened, asked, setup = [], [], []
    monkeypatch.setattr(help_links.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    answer = [help_links.QMessageBox.StandardButton.No]
    monkeypatch.setattr(help_links.QMessageBox, "question", lambda *a: asked.append(a) or answer[0])
    monkeypatch.setattr("gui.components.capability_gate.open_ai_setup", lambda ctx, target, parent: setup.append(target))
    for address in ("file:///etc/passwd", "javascript:alert(1)", "ftp://example.com", "run:rm"):
        _click(window, address)
    assert not (opened or asked or setup or window.sent)
    _click(window, "https://example.com/page")
    assert asked and not opened
    answer[0] = help_links.QMessageBox.StandardButton.Yes
    _click(window, "https://example.com/page")
    assert opened == ["https://example.com/page"]
    _click(window, "settings:backend:ollama")
    _click(window, "dock:notes")
    assert setup == ["backend:ollama"]
    assert window.sent[-1][0] == HelpIntent.OPEN_DOCK and window.sent[-1][1].dock_id == "notes"


def test_topic_links_and_back(window):
    window.show_topic("core.privacy")
    _click(window, "topic:core.limits")
    assert window.page.topic.id == "core.limits"
    window.page.back.click()
    assert window.page.topic.id == "core.privacy"


def test_field_tips_and_plugin_pages(window):
    registry = window._get_registry()
    tip = next(t for t in registry.all_topics() if not t.browsable)
    window.show_topic(tip.id)
    assert window.page.topic is tip and window._topic_list.currentItem() is None
    registry.register(HelpTopic(id="demo.page", title="Demo", summary="S", body="B", category="Mine", plugin_id="demo"))
    window.show_topic("demo.page")
    assert "From the plugin “demo”" in _text(window)


def test_it_fits_a_small_screen(window):
    assert window.minimumSizeHint().width() <= 960 and window.minimumSizeHint().height() <= 493
    assert window.minimumWidth() <= 960 and window.minimumHeight() <= 493


def test_tutorials_of_hidden_features_are_not_offered(window, monkeypatch):
    from core.registries.release_availability import RELEASE
    monkeypatch.setitem(RELEASE, "demo_feature", "hidden")
    window._ctx.help_service.walkthroughs.register_data({
        "id": "demo.agent", "title": "Demo of a hidden feature", "release": "demo_feature",
        "steps": [{"id": "a", "title": "A", "text": "x"}]})
    names = lambda: [window._tutorials_list.item(i).text() for i in range(window._tutorials_list.count())]
    window.show_tutorials_tab()
    assert names() and not any("Demo of" in name for name in names())
    monkeypatch.setenv("PAPYRUS_FEATURES", "demo_feature=on")
    window.show_tutorials_tab()
    assert any("Demo of" in name for name in names())


def test_every_built_in_dock_has_a_page(window):
    import re
    from pathlib import Path
    from gui.help.dock_help import DOCK_TOPICS
    source = Path("gui/managers/dock_registry.py").read_text(encoding="utf-8")
    assert set(re.findall(r'DockDefinition\("(\w+)"', source)) == set(DOCK_TOPICS)
    registry = window._get_registry()
    assert all(registry.is_listed(registry.get(topic)) for topic in DOCK_TOPICS.values())


def test_help_button_in_the_title_bar_and_f1(app):
    from PySide6.QtWidgets import QDockWidget, QLineEdit, QMainWindow, QToolButton
    from core.help.ui_target_registry import UITargetRegistry
    from gui.help import f1_help_handler
    from gui.help.dock_help import attach_dock_help
    main, bus, sent = QMainWindow(), _Bus(), []
    bus.help_action_requested.connect(lambda intent, payload: sent.append((intent, payload.topic_id)))
    dock = QDockWidget("Citations", main)
    field = QLineEdit()
    dock.setWidget(field)
    attach_dock_help(dock, "citations", SimpleNamespace(bus=bus))
    attach_dock_help(dock, "citations", SimpleNamespace(bus=bus))
    main.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    main.resize(700, 400)
    main.show()
    app.processEvents()
    buttons = dock.findChildren(QToolButton, "DockHelpButton")
    native = dock.findChild(QToolButton, "qt_dockwidget_floatbutton") or dock.findChild(QObject, "qt_dockwidget_floatbutton")
    assert len(buttons) == 1 and buttons[0].isVisible()
    assert buttons[0].geometry().right() < native.x() and buttons[0].geometry().bottom() < field.y() + 2
    buttons[0].click()
    original = f1_help_handler.QApplication
    f1_help_handler.QApplication = SimpleNamespace(focusWidget=lambda: field)
    try:
        f1_help_handler.handle_f1_help(UITargetRegistry(), bus)
    finally:
        f1_help_handler.QApplication = original
    assert sent == [(HelpIntent.SHOW_TOPIC, "core.citations.overview")] * 2
    main.close()
