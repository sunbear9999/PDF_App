"""Intelligence dock tabs: icon strip, name on hover, sideways scrolling, "On this page" tab, narrow docks."""
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent

from tests.gui.components.test_intelligence_dock_filters_gui import APP, choose, dock  # noqa: F401  (fixture)

NARROW = 340


def _move(strip, index):
    point = QPointF(strip.tabRect(index).center()) if index >= 0 else QPointF(-5, -5)
    strip.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, point, point, Qt.MouseButton.NoButton,
                                     Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def _index(dock, view_id):
    return next(i for i in range(dock.tabs.count()) if dock.tabs.widget(i).property("intelligence_view_id") == view_id)


def test_tabs_show_an_icon_and_the_hovered_tab_shows_its_name(dock):
    strip = dock.tabs.strip
    assert strip.count() == dock.tabs.count()
    people = _index(dock, "entities")
    assert strip.tabText(people) == "" and not strip.tabIcon(people).isNull() and dock.tabs.tabText(people) == "People && Places"
    assert "People & Places:" in strip.tabToolTip(people) and strip.accessibleTabName(people) == "People & Places"
    dock.show()
    APP.processEvents()
    places = [strip.tabRect(i) for i in range(strip.count())]
    _move(strip, people)
    label = strip.window()._toolbar_hover_pill
    assert label.isVisible() and label.text() == "People & Places" and label.width() >= label.sizeHint().width()
    assert [strip.tabRect(i) for i in range(strip.count())] == places     # the name is laid over; no tab moves
    APP.sendEvent(strip, QEvent(QEvent.Type.Leave))
    assert not label.isVisible() and not strip.tabIcon(people).isNull()


def test_the_strip_and_the_tabs_stay_in_step(dock):
    strip = dock.tabs.strip
    strip.setCurrentIndex(_index(dock, "notes"))                      # a click on the strip ...
    APP.processEvents()
    assert dock.tabs.currentWidget().property("intelligence_view_id") == "notes"   # ... selects the view
    choose(dock, "entities")                                          # built on first selection
    assert strip.count() == dock.tabs.count() and strip.currentIndex() == dock.tabs.currentIndex()
    assert strip._names[strip.currentIndex()][0] == "user"


def test_on_this_page_is_its_own_tab(dock):
    assert dock.page_panel is not None and not dock.page_panel.toggle.isVisibleTo(dock.page_panel)
    dock.toggle_page_panel()
    assert dock.tabs.currentWidget() is dock.page_panel
    assert dock.tabs.strip.currentIndex() == _index(dock, "on_this_page")


def test_a_narrow_dock_scrolls_the_tabs_and_keeps_its_lists_usable(dock):
    dock.resize(NARROW, 600)
    dock.show()
    for view_id in ("entities", "artifacts", "claims"):
        choose(dock, view_id)
    APP.processEvents()
    assert dock.minimumSizeHint().width() <= NARROW          # filter rows wrap instead of widening the dock
    area = dock.tabs.strip_area
    bar = area.horizontalScrollBar()
    assert bar.maximum() > 0 and bar.isVisible()
    before = bar.value()
    area.wheelEvent(QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, -120), Qt.MouseButton.NoButton,
                                Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
    assert bar.value() > before                               # the mouse wheel scrolls sideways
