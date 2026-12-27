"""Shows a thing of the example project that a walkthrough step names. Opens and highlights; changes nothing."""
from __future__ import annotations

from typing import Any, Callable, Optional

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget

from core.events.domains.document_events import DocumentIntent, DocumentPayload
from core.services.example_project import objects as kinds
from core.services.example_project.objects import ProjectObject

JUMP_DELAY_MS = 120         # the viewer loads the document before it can scroll
BOARD_TRIES, BOARD_WAIT_MS = 20, 150

NOT_THERE = "This is no longer in your copy of the example project. You can make a fresh copy in the Welcome Center."


def show_object(app_context: Any, name: str, parent: QWidget, report: Callable[[str], None]) -> bool:
    """``report`` takes a short text for the user. False when there is nothing to show."""
    service = getattr(app_context, "example_project_service", None)
    if service is None or not service.is_open():
        report("Open the example project first.")
        return False
    found = service.find(name)
    if found is None:
        report(NOT_THERE)
        return False
    report("")
    _SHOW[found.kind](app_context, found, parent, report)
    return True


def _open_document(app_context, path: str, source_id: Optional[str] = None) -> None:
    app_context.bus.document_action_requested.emit(DocumentIntent.OPEN, DocumentPayload(path=path, source_id=source_id))


def _document(app_context, found: ProjectObject, _parent, _report) -> None:
    _open_document(app_context, found.place["path"], found.place["source_id"])


def _highlight(app_context, found: ProjectObject, _parent, _report) -> None:
    _open_document(app_context, found.place["path"])
    viewer = getattr(app_context, "viewer", None)
    if viewer is not None and found.place["page"] is not None:
        QTimer.singleShot(JUMP_DELAY_MS, viewer, lambda: viewer.jump_to_annotation(int(found.place["page"]), found.id))


def _card(app_context, found: ProjectObject, _parent, report) -> None:
    _on_board(app_context, found.id, found.place["board"], report)


def _link(app_context, found: ProjectObject, _parent, report) -> None:
    _on_board(app_context, found.place["card"], found.place["board"], report)
    report("The connection starts at the selected card.")


def _on_board(app_context, card: str, board: Any, report) -> None:
    """A workspace that was just opened loads its cards a moment later."""
    from gui.workspace.board_changes import open_view
    board = int(board) if str(board).isdigit() else board
    view = open_view(app_context, board, {card})
    if view is None:
        return

    def select(tries: int) -> None:
        view._focus_graph_node(card, board)
        if card not in view.nodes:
            if tries:
                QTimer.singleShot(BOARD_WAIT_MS, view, lambda: select(tries - 1))
            else:
                report("The board is open, but the card is not on it.")
    select(BOARD_TRIES)


def _extracted(app_context, found: ProjectObject, parent, report) -> None:
    from gui.components.artifact_source_navigator import ArtifactSourceNavigator
    ArtifactSourceNavigator(app_context, report, parent).navigate(found.id)


def _entity(app_context, found: ProjectObject, parent, _report) -> None:
    from gui.components.todo_widgets import open_entity
    open_entity(app_context, {"link": {"artifact_id": found.id, "name": found.place["name"]}}, parent)


_SHOW = {kinds.DOCUMENT: _document, kinds.HIGHLIGHT: _highlight, kinds.CARD: _card, kinds.LINK: _link,
         kinds.EXTRACTED: _extracted, kinds.ENTITY: _entity}
