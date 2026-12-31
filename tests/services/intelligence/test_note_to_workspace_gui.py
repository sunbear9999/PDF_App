"""A note goes straight onto the open board, from the small note box and from the Notes list."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPointF, QRect, QRectF
from PySide6.QtWidgets import QMenu

import gui.workspace.board_changes as board_changes
from gui.components.note_popover import open_note_popover
from gui.components.note_to_workspace import LABEL, NO_BOARD, free_spot, place_notes
from .test_note_popover_gui import _host, _idle, _new_note, _type
from .test_phase6_browsing_completion import tags
from .test_reference_notes import service
from .test_reference_notes_gui import APP, ctx, wait_for


class Card:
    def __init__(self, key, box=(0, 0, 100, 50)):
        self.node_id, self.highlight_id, self.box, self.selected = key, key, QRectF(*box), False

    def sceneBoundingRect(self):
        return self.box

    def pos(self):
        return self.box.topLeft()

    def setPos(self, place):
        self.box.moveTopLeft(place)

    def setSelected(self, on):
        self.selected = on


class Board:
    def __init__(self):
        self.nodes, self.data, self.undo, self.shown = {}, [], 0, None
        self.scene_obj = SimpleNamespace(clearSelection=lambda: [n.setSelected(False) for n in self.nodes.values()])

    def save_state_for_undo(self):
        self.undo += 1

    def add_node_from_annotation(self, card, persist=False):
        assert persist
        self.data.append(card)
        self.nodes[card["id"]] = Card(card["id"])
        return self.nodes[card["id"]]

    def update_scene_bounds(self):
        pass

    def centerOn(self, node):
        self.shown = node


@pytest.fixture
def board(monkeypatch):
    board = Board()
    monkeypatch.setattr(board_changes, "open_view", lambda *_: board)
    return board


def test_the_note_box_adds_the_note_with_the_text_just_typed(ctx, service, board):
    host = _host()
    try:
        highlight = _new_note(service, "old")
        popover = open_note_popover(ctx, host, highlight_ids=[highlight], anchor=QRect(20, 20, 50, 10))
        _idle(popover)
        assert popover.board_btn.isEnabled()
        _type(popover, "why it matters")
        popover.board_btn.click()
        _idle(popover)
        card, = board.data
        stored = service.project_manager.get_highlight(highlight)
        assert (card["id"], card["content"], card["subject"]) == (highlight, "why it matters", stored["text_content"])
        assert card["page_num"] == stored["page_num"] and card["pdf_path"] == stored["doc_id"] and card["source_id"]
        assert card["artifact_ref"]["quote"] == card["subject"]          # keeps its exact link to the source
        assert popover.isVisible() and popover.status.text() == "Added to the board."
        popover.board_btn.click()
        _idle(popover)
        assert len(board.data) == 1 and board.undo == 1 and board.shown.selected
        assert popover.status.text().startswith("Already on the board")
    finally:
        host.close()


def test_right_click_in_the_notes_list_offers_it_for_that_note(ctx, service, board, monkeypatch):
    from gui.docks import notes_dock
    from gui.docks.notes_dock import NotesTab
    tags(service.project_manager)
    first, second = _new_note(service, "one"), _new_note(service, "two")
    tab = NotesTab(ctx)
    try:
        tab.scope_combo.setCurrentIndex(1)
        tab.show()
        wait_for(lambda: tab.collection.model.rowCount() == 2 and tab.collection.selection_timer.isActive() is False)
        labels = []

        class ChoosingMenu(QMenu):
            def exec(self, *_):
                labels.extend(action.text() for action in self.actions())
                next(action for action in self.actions() if action.text() == LABEL).trigger()
        monkeypatch.setattr(notes_dock, "QMenu", ChoosingMenu)
        index = tab.collection.model.index(1)
        tab.collection.view.customContextMenuRequested.emit(tab.collection.view.visualRect(index).center())
        assert labels[0] == LABEL and "Manage Tags" in labels
        assert [card["id"] for card in board.data] == [tab.collection.model.items[1]["annot_id"]]
        assert board.data[0]["id"] in {first, second} and tab.collection.status.text() == "Added to the board."
    finally:
        tab.close()


def test_new_cards_do_not_cover_others():
    card, others = Card("new"), [Card("a"), Card("b", (0, 60, 100, 50))]
    place = free_spot(card, [card, *others])
    assert not any(other.box.intersects(QRectF(place, card.box.size())) for other in others)
    assert free_spot(card, [card]) == QPointF(0, 0)


def test_without_a_board_it_says_so(monkeypatch):
    monkeypatch.setattr(board_changes, "open_view", lambda *_: None)
    assert place_notes(None, [{"annot_id": "x"}]) == NO_BOARD


def test_a_page_without_records_is_skipped():
    from gui.components.paged_collection import PagedCollection
    collection, asked = PagedCollection(None), []
    pages = {"": {"items": [], "next_cursor": "a"}, "a": {"items": [], "next_cursor": "b"},
             "b": {"items": [{"title": "found"}], "next_cursor": ""}}

    def load():
        asked.append(collection.pager.cursor)
        collection.apply(pages[collection.pager.cursor])
    collection.pager.requested.connect(load)
    collection.pager.reset()
    wait_for(lambda: collection.model.rowCount() == 1)
    assert asked == ["", "a", "b"] and not collection.pager.history
