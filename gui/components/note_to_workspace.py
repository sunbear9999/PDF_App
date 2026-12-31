"""Put notes straight on the board that is open, without a stop in the Inbox.

The small note box, the Notes list and its cards all come through ``place_notes``. The card is the same
independent copy the Inbox makes, so a note is on a board only once: a second request shows the card.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtWidgets import QMenu

from gui.icons import with_icon

LABEL = "Add to Workspace"
GAP = 40
NO_BOARD = "Open a project first; a note needs a board to go on."


def note_card(row: Dict[str, Any]) -> Dict[str, Any]:
    """A Notes list row, or a note snapshot with its id, in the form the board takes."""
    reference = row.get("artifact_ref") or {}
    return {"id": row["annot_id"], "subject": row.get("subject") or "", "content": row.get("content") or "",
            "pdf_path": row.get("pdf_path"), "page_num": row.get("page_num"),
            "color": row.get("color"), "artifact_ref": reference, "source_id": reference.get("source_id")}


def place_notes(ctx: Any, rows: Iterable[Dict[str, Any]]) -> str:
    """Add the notes to the open board as one undo step, select them, and say what happened."""
    from gui.workspace.board_changes import open_view
    cards = [note_card(row) for row in rows if row.get("annot_id")]
    view = open_view(ctx, None, {card["id"] for card in cards}) if cards else None
    if view is None:
        return NO_BOARD
    there = {key: node for node in view.nodes.values() for key in (node.node_id, getattr(node, "highlight_id", None)) if key}
    fresh = [card for card in cards if card["id"] not in there]
    shown = [there[card["id"]] for card in cards if card["id"] in there]
    if fresh:
        view.save_state_for_undo()
        for card in fresh:
            node = view.add_node_from_annotation(card, persist=True)
            node.setPos(free_spot(node, view.nodes.values()))
            shown.append(node)
        view.update_scene_bounds()
    view.scene_obj.clearSelection()
    for node in shown:
        node.setSelected(True)
    view.centerOn(shown[-1])
    if not fresh:
        return "Already on the board; the card is selected."
    return "Added to the board." if len(fresh) == 1 else f"Added {len(fresh)} notes to the board."


def free_spot(node: Any, others: Iterable[Any]) -> QPointF:
    """The node's own place, or the first free one below it."""
    taken = [other.sceneBoundingRect() for other in others if other is not node]
    box = QRectF(node.sceneBoundingRect())
    start = box.top()
    while True:
        hit = next((rect for rect in taken if rect.intersects(box)), None)
        if hit is None:
            return node.pos() + QPointF(0, box.top() - start)
        box.moveTop(hit.bottom() + GAP)


def add_menu_item(menu: QMenu, ctx: Any, rows: List[Dict[str, Any]], report=None) -> None:
    action = with_icon(menu.addAction(LABEL), "pin")
    action.setToolTip("Put this note on the open board as a card, without going through the Inbox.")
    action.setEnabled(bool(rows))
    action.triggered.connect(lambda *_: (report or (lambda _text: None))(place_notes(ctx, rows)))
