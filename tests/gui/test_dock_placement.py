"""New docks open opposite the active dock: as a tab of the dock there, or beside the active one."""
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDockWidget, QLabel, QMainWindow

from gui.managers.dock_placement import DockPlacement

APP = QApplication.instance() or QApplication([])
L, R = Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.RightDockWidgetArea


def _dock(window, name, area):
    dock = QDockWidget(name, window)
    dock.setObjectName(name)
    dock.setWidget(QLabel(name))
    window.addDockWidget(area, dock)
    return dock


def _window():
    window = QMainWindow()
    window.setCentralWidget(QLabel("centre"))
    window.centralWidget().hide()
    window.resize(1600, 900)
    explorer = _dock(window, "DocExplorerDock", L)
    left = _dock(window, "ResearchWalkthroughDock", L)
    window.splitDockWidget(explorer, left, Qt.Orientation.Horizontal)
    viewer = _dock(window, "PDFViewerDock", R)
    window.show()
    QTest.qWait(20)
    return window, explorer, left, viewer


def test_new_dock_joins_the_dock_opposite_the_active_one_as_a_tab():
    window, _explorer, left, viewer = _window()
    placement = DockPlacement(window)
    placement.note_active(left)
    research = _dock(window, "SingleResearchDock", R)
    placement.place(research, R)
    QTest.qWait(20)
    assert research in window.tabifiedDockWidgets(viewer)
    notes = _dock(window, "NotesDock", R)                 # research is now active (right): notes go left
    placement.place(notes, R)
    QTest.qWait(20)
    assert notes in window.tabifiedDockWidgets(left)
    window.close()


def test_an_empty_opposite_side_gets_a_split_beside_the_active_dock():
    window, _explorer, left, viewer = _window()
    viewer.close()
    QTest.qWait(20)
    placement = DockPlacement(window)
    placement.note_active(left)
    essay = _dock(window, "EssayDock", L)
    placement.place(essay, L)
    QTest.qWait(20)
    assert not window.tabifiedDockWidgets(essay)
    assert placement.side_of(essay) != placement.side_of(left)       # beside it, on the other half
    assert placement.active_dock() is essay
    window.close()
