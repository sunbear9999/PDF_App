"""Tabs in narrow places: names never cut off, arrows visible and never covered."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QTabWidget, QToolButton, QVBoxLayout, QWidget

from gui.components.tab_strip import SectionTabs
from gui.docks.intelligence_tab_strip import IntelligenceTabs
from gui.utils.button_fit import keep_buttons_whole

NAMES = ["AI Setup", "Reading", "Workspace", "Memory", "Notifications", "LLM Controls", "Shortcuts", "Import && Export"]


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app):
    widget = QWidget()
    QVBoxLayout(widget)
    yield widget
    widget.close()


def _show(app, window, width):
    window.resize(width, 300)
    window.show()
    for _ in range(5):
        app.processEvents()


def _point_at(bar, index):
    at = QPointF(bar.tabRect(index).center())
    QApplication.sendEvent(bar, QMouseEvent(QEvent.Type.MouseMove, at, bar.mapToGlobal(at), Qt.MouseButton.NoButton,
                                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def _label(window):
    return getattr(window, "_toolbar_hover_pill", None)


def test_last_intelligence_tab_shows_its_whole_name_in_a_narrow_dock(app, window):
    tabs = IntelligenceTabs(lambda _widget: "book")
    for name in ("Overview", "Notes", "People", "Dates", "Places", "Maps", "Key arguments and evidence"):
        tabs.addTab(QWidget(), name)
    window.layout().addWidget(tabs.strip_area)
    window.layout().addWidget(tabs)
    _show(app, window, tabs.strip.sizeHint().width() + 24)
    before = tabs.strip.sizeHint()
    _point_at(tabs.strip, 6)
    label = _label(window)
    assert label.isVisible() and label.text() == "Key arguments and evidence"
    assert label.width() >= label.sizeHint().width() and window.rect().contains(label.geometry())
    assert tabs.strip.sizeHint() == before                                   # no tab moved
    QApplication.sendEvent(tabs.strip, QEvent(QEvent.Type.Leave))
    assert not label.isVisible() and tabs.tabText(6) == "Key arguments and evidence"
    tabs.removeTab(0)
    assert tabs.strip.count() == 6 and tabs.strip.currentIndex() == tabs.currentIndex()


def _sections(app, window, width):
    tabs = SectionTabs(name="settings sections")
    for name in NAMES:
        tabs.addTab(QWidget(), name)
    window.layout().addWidget(tabs.header)
    window.layout().addWidget(tabs)
    _show(app, window, width)
    return tabs


def test_section_arrows_sit_under_the_tabs_and_reach_every_section(app, window):
    tabs = _sections(app, window, 420)
    keep_buttons_whole(window)
    header = tabs.header
    assert header.row.isVisible() and header.row.y() >= tabs.strip_area.geometry().bottom()
    assert header.next.height() >= 32 and not header.previous.isEnabled() and header.next.text() == "Reading"
    seen = [tabs.currentIndex()]
    while header.next.isEnabled():
        header.next.click()
        app.processEvents()
        seen.append(tabs.currentIndex())
        assert tabs.strip.visibleRegion().boundingRect().contains(tabs.strip.tabRect(tabs.currentIndex()).center())
    assert seen == list(range(len(NAMES))) and header.place.text() == "8 of 8"
    header.previous.click()
    assert tabs.currentIndex() == 6 and tabs.strip.currentIndex() == 6
    tabs.strip.setCurrentIndex(2)                                            # clicking a tab still works
    assert tabs.currentIndex() == 2


def test_section_arrows_hide_when_every_tab_fits(app, window):
    assert not _sections(app, window, 1600).header.row.isVisible()


def test_tab_name_never_covers_the_arrows_of_other_tab_bars(app, window):
    tabs = QTabWidget()
    for name in NAMES:
        tabs.addTab(QWidget(), name)
    window.layout().addWidget(tabs)
    _show(app, window, 330)
    keep_buttons_whole(window)
    bar = tabs.tabBar()
    arrows = [a for a in bar.findChildren(QToolButton) if a.isVisible()]
    assert len(arrows) == 2
    first = min(a.x() for a in arrows)
    cut = next(i for i in range(bar.count()) if bar.tabRect(i).right() >= first)
    _point_at(bar, cut)
    label = _label(window)
    assert label.isVisible() and label.geometry().right() < bar.mapTo(window, QPoint(first, 0)).x()
    at = QPointF(1, 1)
    QApplication.sendEvent(arrows[0], QEnterEvent(at, at, at))
    assert not label.isVisible()                                             # the arrow under the pointer is seen
    _point_at(bar, cut)
    assert label.isVisible()


def test_walkthrough_closed_right_after_a_theme_change_raises_nothing(app):
    """Its delayed refresh used to reach a deleted label; PySide can crash after such an error."""
    calls = []

    class Panel(QWidget):
        _example_card = None
        _disclaimer_card = SimpleNamespace(refresh_style=lambda _role: None)

        def _render_step(self):
            calls.append(1)
    from gui.help.walkthrough_panel import ResearchWalkthroughPanel
    panel = Panel()
    ResearchWalkthroughPanel.update_theme(panel)
    panel.deleteLater()
    QApplication.sendPostedEvents(panel, QEvent.Type.DeferredDelete)
    app.processEvents()
    assert calls == []
