"""Suggested board changes: reviewed first, applied as one undo step, quotes highlighted before their card is added."""
import gc
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from core.services.gui_bridge.workspace_annotation_service import WorkspaceAnnotationService
from gui.docks.unified_research.components.board_changes_bubble import BoardChangesBubble
from gui.docks.unified_research.components.history_renderer import ChatHistoryRenderer
from gui.workspace import board_changes
from test_workspace_ai_groups_prefs_gui import BoardView, _card


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    return existing if isinstance(existing, QApplication) else QApplication([])


@pytest.fixture
def notices(monkeypatch):
    seen = []
    monkeypatch.setattr(board_changes, "_notify", lambda text, level="info": seen.append((level, text)))
    return seen


class Board(BoardView):
    current_workspace_id = 1

    def __init__(self):
        super().__init__()
        self.workspace_annotation_service = WorkspaceAnnotationService(self._ctx)
        self.sent = []

    def _pm(self):
        return SimpleNamespace(get_source_record=lambda _id: {"path": "/p/Turnout.pdf"})

    def _commit_node_text(self, node, text):
        node.note = node.entity_properties["text"] = node.entity_properties["note_text"] = text

    def _focus_graph_node(self, *_):
        pass

    def update_scene_bounds(self):
        pass

    _emit_node_added = _emit_node_updated = _queue_background_embedding = lambda self, *args: self.sent.append(args)


QUOTE = {"id": "ai:q", "type": "entity.quote", "text": "Turnout rose by six points.", "note": "The size", "fields": {}, "check": "",
         "source": {"artifact_id": "p", "source_id": "s", "source_type": "pdf", "doc_name": "Turnout.pdf", "page": 8}}
CLAIM = {"id": "ai:c", "type": "entity.claim", "text": "Ballots matter.", "note": "", "fields": {"argument_role": "thesis"},
         "check": "", "source": {}}
UNFOUND = {"id": "ai:u", "type": "entity.text", "text": "Not in a source.", "note": "", "fields": {}, "check": "Not found.", "source": {}}


def link(identity, source, target, kind="relation.supports"):
    return {"id": identity, "source": source, "target": target, "type": kind, "label": "supports", "note": "measured",
            "source_title": source, "target_title": target}


def proposal(**changes):
    return {"plan": ["Back the claim"], "cards": [QUOTE, CLAIM, UNFOUND], "dropped": 0, "workspace_id": 1, "trace_id": "t",
            "edits": [{"node_id": "old", "title": "Old", "type": "entity.claim", "before": {"text": "Old", "stance": ""},
                       "after": {"text": "Sharper", "stance": "pro"}}],
            "links": [link("ai:l1", "ai:q", "ai:c"), link("ai:l2", "ai:c", "old"), link("ai:l3", "ai:u", "ai:c", "relation.basic")],
            **changes}


def delete_now(app, *widgets):
    """Delete on this thread. A board and its review window refer to each other, so Python would free them
    whenever the garbage collector runs, also inside a later test's worker thread, which crashes Qt."""
    for widget in widgets:
        widget.nodes.clear()
        widget.edges.clear()
        widget.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()


@pytest.fixture
def view(app, monkeypatch):
    view = Board()
    _card(view, "old", "Old", 0, 0)
    row = {"id": "LinkedNote|1", "doc_id": "/p/Turnout.pdf", "page_num": 8, "text_content": QUOTE["text"], "note_content": "The size",
           "source_id": "s", "color": "#b366ff", "rect_coords": "{}"}
    view.saved = {"ai:q": {"highlight": row, "existing": False}}
    view._ctx.reference_note_service = SimpleNamespace(project_identity=(1, 2))

    def runner(self, _notes):
        def start(_operation, quotes, **_kwargs):
            view.asked = quotes
            self._runner = SimpleNamespace(result=view.saved)
            self._saved("save_quotes")
            return True
        return SimpleNamespace(start=start)
    monkeypatch.setattr(board_changes.BoardChanges, "runner", runner)
    yield view
    delete_now(app, view)


def test_nothing_changes_until_the_user_adds_it(view, notices):
    assert board_changes.review(view, proposal())
    assert list(view.nodes) == ["old"] and view.undo_points == 0 and not notices
    view._board_changes.dialog.close()


def test_ticked_items_are_applied_as_one_undo_step(view, notices):
    board_changes.review(view, proposal())
    dialog = view._board_changes.dialog
    assert [row["tick"].isChecked() for row in dialog.card_rows] == [True, True, False]
    assert dialog.link_rows[2]["tick"].isEnabled() is False          # its card is not ticked
    dialog.apply()
    quote, claim, old = view.nodes["LinkedNote|1"], view.nodes["ai:c"], view.nodes["old"]
    assert view.undo_points == 1 and "ai:u" not in view.nodes
    assert quote.highlight_id == "LinkedNote|1" and quote.quote == QUOTE["text"] and quote.note == "The size"
    for node in (quote, claim):
        assert node.entity_state["ai_generated"] and not node.entity_state["is_verified"]
    assert claim.entity_properties["argument_role"] == "thesis"
    assert old.note == "Sharper" and old.entity_properties["stance"] == "pro" and not old.entity_state.get("ai_generated")
    assert [(e.source_node, e.dest_node, e.relation_type) for e in view.edges] == [
        (quote, claim, "relation.supports"), (claim, old, "relation.supports")]
    assert notices == [("success", "2 cards added, 1 card updated, 2 connections added.")]


def test_long_text_is_shown_in_full(view, notices):
    long = {**CLAIM, "text": "Voter education explains most of the change in turnout across every district studied. " * 4}
    board_changes.review(view, proposal(cards=[long], links=[]))
    view._board_changes.dialog.apply()
    shown = view.nodes["ai:c"].text_item
    assert not shown.toPlainText().endswith("...") and shown.font().pointSize() >= 11


def test_new_cards_do_not_cover_existing_ones(view, notices):
    _card(view, "beside", "In the way", 300, 0)
    board_changes.review(view, proposal())
    view._board_changes.dialog.apply()
    boxes = [node.rect().translated(node.pos()) for node in view.nodes.values()]
    assert not any(a.intersects(b) for i, a in enumerate(boxes) for b in boxes[i + 1:])


def test_user_changes_in_the_window_are_what_is_added(view, notices):
    board_changes.review(view, proposal())
    dialog = view._board_changes.dialog
    dialog.card_rows[0]["note"].setText("Mine")
    dialog.card_rows[1]["text"].setPlainText("Ballots matter a lot.")
    box = dialog.card_rows[1]["type"]
    box.setCurrentIndex(box.findData("entity.question"))
    dialog.apply()
    assert view.asked[0]["note"] == "Mine" and view.asked[0]["suggested_note"] == "The size"
    card = view.nodes["ai:c"]
    assert card.entity_type == "entity.question" and card.note == "Ballots matter a lot."
    assert "argument_role" not in card.entity_properties
    registry = view._ctx.ontology_registry
    assert all(registry.validate_relation(e.relation_type, e.source_node.entity_type, e.dest_node.entity_type) for e in view.edges)


def test_opening_the_same_suggestions_again_adds_nothing_twice(view, notices):
    board_changes.review(view, proposal())
    view._board_changes.dialog.apply()
    board_changes.review(view, proposal())
    dialog = view._board_changes.dialog
    assert not dialog.card_rows[0]["tick"].isEnabled() and not dialog.edit_rows[0]["tick"].isEnabled()
    dialog.apply()
    assert len(view.nodes) == 3 and len(view.edges) == 2


def test_card_edited_since_the_suggestion_is_left_alone(view, notices):
    view._commit_node_text(view.nodes["old"], "My newer text")
    board_changes.review(view, proposal())
    row = view._board_changes.dialog.edit_rows[0]
    assert not row["tick"].isEnabled()
    view._board_changes.dialog.apply()
    assert view.nodes["old"].note == "My newer text"


def test_quote_without_a_highlight_is_added_and_says_why(view, notices):
    view.saved = {"ai:q": {"reason": "It runs across two text blocks."}}
    board_changes.review(view, proposal())
    view._board_changes.dialog.apply()
    node = view.nodes["ai:q"]
    assert node.quote == QUOTE["text"] and not node.highlight_id and node.pdf_path == "/p/Turnout.pdf" and node.page_num == 8
    assert notices[0][0] == "warning" and "two text blocks" in notices[0][1]


def test_suggestions_for_a_missing_board_are_not_put_on_another(view, notices):
    assert not board_changes.review(view, proposal(workspace_id=7))
    assert notices[0][0] == "warning" and list(view.nodes) == ["old"]


def test_chat_line_counts_and_asks_for_the_review(app):
    bubble = BoardChangesBubble(proposal())
    assert bubble.label.text() == "Suggested for your board: 3 new cards, 1 change, 3 connections"
    assert BoardChangesBubble(proposal(cards=[], edits=[], links=[])).button is None


def test_review_uses_one_open_workspace_or_opens_one(app, view, monkeypatch):
    other, stale, asked = Board(), Board(), []
    other.current_workspace_id = 2
    monkeypatch.setattr(board_changes, "review", lambda target, _proposal: asked.append(target) or True)
    manager = SimpleNamespace(get_inner_widgets=lambda _id: [other, stale, view])
    bubble = BoardChangesBubble(proposal(), SimpleNamespace(dock_manager=manager))
    bubble.button.click()
    fresh = Board()
    fresh._sync_workspace = lambda: asked.append("loaded")
    manager.get_inner_widgets = lambda _id: []
    manager.spawn = lambda _id: SimpleNamespace(widget=lambda: fresh)
    bubble.button.click()
    assert asked == [view, "loaded", fresh]
    delete_now(app, other, stale, fresh)


def test_saved_chat_shows_the_suggestions_again():
    assert ChatHistoryRenderer._is_chat_message([{"type": "board_changes", "proposal": {}}, {"type": "hide_status"}])
