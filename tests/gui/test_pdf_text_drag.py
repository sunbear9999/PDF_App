"""The left button in the PDF viewer: dragging over text selects, clicking follows, dragging beside it moves the page."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

import fitz
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from gui.components.pdf_viewer import PDFViewer
from gui.components.text_drag import on_text

APP = QApplication.instance() or QApplication([])
LEFT, RIGHT, NONE = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton, Qt.MouseButton.NoButton


@pytest.fixture
def viewer(tmp_path):
    path = tmp_path / "a.pdf"
    document = fitz.open()
    document.new_page()
    document.new_page()
    page = document[0]
    page.insert_text((100, 100), "Trees cool the city in summer", fontsize=14)
    page.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(100, 185, 160, 205), "page": 1})
    page.insert_text((100, 200), "Reference to page two", fontsize=14)
    document.save(path)
    document.close()
    view = PDFViewer()
    view.resize(900, 700)
    view.pdf_path = str(path)
    view.load_document(fitz.open(path))
    view.show()
    for _ in range(200):
        if 0 in view.rendered_pages and view.page_pixmaps[0].isVisible():
            break
        QTest.qWait(10)
    yield view
    view.worker.stop()
    view.worker.wait()
    view.close()
    view.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _mouse(view, kind, x, y, button, held, keys=Qt.KeyboardModifier.NoModifier):
    place = QPointF(view.mapFromScene(view.page_pixmaps[0].mapToScene(x * view.base_zoom, y * view.base_zoom)))
    event = QMouseEvent(kind, place, QPointF(view.viewport().mapToGlobal(place.toPoint())), button, held, keys)
    QApplication.sendEvent(view.viewport(), event)


def _drag(view, start, end, button=LEFT):
    _mouse(view, QEvent.Type.MouseButtonPress, *start, button, button)
    for part in (0.3, 0.6, 1.0):
        _mouse(view, QEvent.Type.MouseMove, *(a + (b - a) * part for a, b in zip(start, end)), NONE, button)
    _mouse(view, QEvent.Type.MouseButtonRelease, *end, button, NONE)


def _click(view, x, y, button=LEFT):
    _mouse(view, QEvent.Type.MouseButtonPress, x, y, button, button)
    _mouse(view, QEvent.Type.MouseButtonRelease, x, y, button, NONE)


def test_the_left_button_selects_and_a_click_takes_it_away(viewer):
    _drag(viewer, (102, 96), (290, 96))
    assert viewer.annot_manager.selected_text() == "Trees cool the city in summer"
    assert not viewer.annot_manager.is_selecting
    _click(viewer, 120, 96)
    assert not viewer.annot_manager.has_selection() and not viewer.annot_manager.temp_highlights


def test_starting_just_before_the_first_letter_works_too(viewer):
    _drag(viewer, (92, 96), (155, 96))
    assert viewer.annot_manager.selected_text().startswith("Trees cool")


def test_the_right_button_opens_the_menu_and_selects_nothing(viewer, monkeypatch):
    menus = []
    monkeypatch.setattr(viewer.annot_manager, "show_context_menu", menus.append)
    _drag(viewer, (102, 96), (290, 96), RIGHT)
    assert not viewer.annot_manager.has_selection() and not menus
    _drag(viewer, (102, 96), (290, 96))
    _click(viewer, 150, 96, RIGHT)
    assert len(menus) == 1 and viewer.annot_manager.has_selection()


def test_a_link_opens_on_a_click_and_can_be_selected_by_dragging(viewer, monkeypatch):
    pages = []
    monkeypatch.setattr(viewer, "jump_to_page", pages.append)
    _drag(viewer, (102, 196), (230, 196))
    assert not pages and viewer.annot_manager.selected_text().startswith("Reference to")
    _click(viewer, 120, 196)
    assert pages == [1]


def test_a_highlight_opens_on_a_click_and_can_be_selected_by_dragging(viewer, monkeypatch):
    opened = []
    monkeypatch.setattr(viewer.note_hits, "is_over", lambda _place: True)
    monkeypatch.setattr(viewer.note_hits, "press", lambda place: opened.append(place) or True)
    _drag(viewer, (102, 96), (290, 96))
    assert not opened and viewer.annot_manager.has_selection()
    _click(viewer, 120, 96)
    assert len(opened) == 1


def test_dragging_beside_the_text_moves_the_page(viewer):
    bar = viewer.verticalScrollBar()
    before = bar.value()
    _drag(viewer, (400, 400), (400, 300))
    assert bar.value() > before and not viewer.annot_manager.has_selection()


def test_near_a_word_counts_as_text():
    word = [(100, 100, 140, 110, "tree")]
    assert on_text(word, 95, 105) and on_text(word, 120, 114)
    assert not on_text(word, 80, 105) and not on_text(word, 120, 130)
