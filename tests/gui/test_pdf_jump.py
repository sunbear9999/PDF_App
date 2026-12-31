"""One click on "Jump to source" opens the paper and shows the place, whatever is on screen."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

import fitz
import shiboken6
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget

from core.events.domains.document_events import (
    DocumentEvent, DocumentEventPayload, DocumentIntent, DocumentPayload,
)
from core.events.event_bus import EventBus
from gui.components.pdf_anchor_navigation import show_pdf_anchor
from gui.components.pdf_viewer import PDFViewer

APP = QApplication.instance() or QApplication([])
FAR, RECT = 15, [100, 385, 160, 405]


@pytest.fixture
def desk(tmp_path):
    """A viewer in a stack, and the part of the document service that opens a file."""
    for name in ("one", "two"):
        document = fitz.open()
        for number in range(20):
            document.new_page().insert_text((100, 400), f"Page {number + 1}")
        document.save(tmp_path / f"{name}.pdf")
        document.close()
    stack, viewer, other = QStackedWidget(), PDFViewer(), QWidget()
    stack.addWidget(viewer)
    stack.addWidget(other)
    stack.resize(900, 700)
    stack.show()
    bus, opened = EventBus.get_instance(), []

    def open_file(intent, payload):
        if intent == DocumentIntent.OPEN and payload.path and (tmp_path / payload.path).exists():
            opened.append(payload.path)
            stack.setCurrentWidget(viewer)
            bus.document_opened.emit(DocumentEvent.DOCUMENT_OPENED, DocumentEventPayload(
                path=payload.path, source_type="pdf", doc=fitz.open(payload.path)))
    bus.document_action_requested.connect(open_file)
    viewer.stack, viewer.other, viewer.opened = stack, other, opened
    viewer.one, viewer.two = str(tmp_path / "one.pdf"), str(tmp_path / "two.pdf")
    yield viewer
    bus.document_action_requested.disconnect(open_file)
    if viewer.worker:
        viewer.worker.stop()
        viewer.worker.wait()
    shiboken6.delete(stack)                # a viewer left behind would answer the next test's requests


def _ask(intent=DocumentIntent.JUMP_TO_LOCATION, **where):
    EventBus.get_instance().document_action_requested.emit(intent, DocumentPayload(**where))
    QTest.qWait(250)


def _shows(viewer, page):
    return viewer.mapToScene(viewer.viewport().rect()).boundingRect().intersects(viewer.page_rects[page])


@pytest.mark.parametrize("where", [{}, {"rects": [RECT]}, {"annot_id": "not in the file"}])
def test_one_request_opens_the_paper_at_the_place(desk, where):
    _ask(DocumentIntent.OPEN, path=desk.one)
    _ask(path=desk.two, page_num=FAR, **where)
    assert desk.pdf_path == desk.two and _shows(desk, FAR) and not _shows(desk, 0)
    assert bool(desk.reading_position.marks) == ("rects" in where)


@pytest.mark.parametrize("rects", [[], [RECT]])
def test_a_resolved_passage_is_reached_and_marked_once(desk, rects):
    _ask(DocumentIntent.OPEN, path=desk.one)
    assert show_pdf_anchor(desk, desk.two, [{"page_index": FAR, "rects": rects}])
    QTest.qWait(400)
    assert desk.pdf_path == desk.two and _shows(desk, FAR)
    assert len(desk.search_highlight_items) == len(rects)


def test_a_paper_that_is_already_open_is_not_loaded_again(desk):
    _ask(DocumentIntent.OPEN, path=desk.one)
    _ask(path=desk.one, page_num=FAR)
    assert desk.opened == [desk.one] and _shows(desk, FAR)


def test_a_paper_hidden_behind_another_viewer_is_brought_back(desk):
    _ask(DocumentIntent.OPEN, path=desk.one)
    desk.stack.setCurrentWidget(desk.other)
    _ask(path=desk.one, page_num=FAR)
    assert desk.stack.currentWidget() is desk and _shows(desk, FAR)


def test_a_missing_file_leaves_no_jump_behind(desk):
    _ask(path=desk.two + ".gone", page_num=FAR)
    _ask(DocumentIntent.OPEN, path=desk.one)
    assert _shows(desk, 0) and not _shows(desk, FAR)


def test_the_last_of_two_quick_jumps_wins(desk):
    bus = EventBus.get_instance()
    for path, page in ((desk.one, 5), (desk.two, FAR)):
        bus.document_action_requested.emit(DocumentIntent.JUMP_TO_LOCATION, DocumentPayload(path=path, page_num=page))
    QTest.qWait(250)
    assert desk.pdf_path == desk.two and _shows(desk, FAR)


def test_a_project_highlight_is_shown_when_its_place_arrives(desk):
    _ask(path=desk.two, page_num=FAR, annot_id="highlight:1")
    assert not desk.reading_position.marks
    desk.project_highlights.hits[FAR] = [{"highlight_id": "highlight:1", "rects": [RECT]}]
    desk.project_highlights.page_loaded.emit(FAR)
    assert len(desk.reading_position.marks) == 1


def test_back_returns_through_every_jump_also_to_another_paper(desk):
    _ask(path=desk.one, page_num=FAR)
    first = desk.verticalScrollBar().value()
    _ask(path=desk.two, page_num=3)
    second = desk.verticalScrollBar().value()
    _ask(path=desk.two, page_num=9)
    for path, place in ((desk.two, second), (desk.one, first)):
        desk.link_hover.back()
        QTest.qWait(250)
        assert (desk.pdf_path, desk.verticalScrollBar().value()) == (path, place)
    assert not desk.link_hover.history                     # going back is not itself a jump
    desk.link_hover.back()                                 # nothing left: stays where it is
    assert desk.pdf_path == desk.one


def test_stepping_through_search_hits_is_one_place_to_return_from(desk):
    _ask(DocumentIntent.OPEN, path=desk.one)
    desk._app_ctx = SimpleNamespace(project_manager=SimpleNamespace(get_doc=lambda _path: desk.doc))
    desk.execute_search("Page", "Current Document", False)
    desk.next_search_hit()
    desk.next_search_hit()
    assert len(desk.link_hover.history) == 1


def test_alt_left_works_while_another_panel_has_the_focus(tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QHBoxLayout, QPushButton
    from gui.managers.keybinding_registry import KeybindingRegistry, build_builtin_key_specs
    window, keys = QWidget(), KeybindingRegistry(str(tmp_path))
    keys.register_many(build_builtin_key_specs())
    viewer = PDFViewer(SimpleNamespace(bus=EventBus.get_instance(), keybinding_registry=keys))
    button, went = QPushButton("Show"), []
    row = QHBoxLayout(window)
    row.addWidget(button)
    row.addWidget(viewer)
    window.show()
    window.activateWindow()
    button.setFocus()
    viewer.link_hover.history = [("a.pdf", 0, 0)]
    viewer.places.to = lambda path, *_args, **_options: went.append(path)
    QTest.qWait(50)
    QTest.keyClick(button, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    assert went == ["a.pdf"]
    shiboken6.delete(window)


def test_the_main_window_has_its_shortcut_registry_before_it_builds_the_viewer():
    """Widgets bind while they are built; without the registry their shortcuts are silently missing."""
    import inspect
    from gui.main_window import MainWindow
    source = inspect.getsource(MainWindow.__init__)
    assert source.index("app_context.keybinding_registry =") < source.index("SourceViewerHost(")


def test_words_are_marked_as_whole_lines():
    from gui.components.pdf_jump import whole_lines
    words = [[10, 10, 30, 20], [33, 10, 60, 20], [10, 22, 40, 32], [300, 22, 340, 32]]
    assert whole_lines(words) == [[10, 10, 60, 20], [10, 22, 40, 32], [300, 22, 340, 32]]
