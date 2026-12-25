"""Jump to Source for every card that came from a source: quotes, charts, benchmarks, data.

Quotes and highlights keep their precise path (artifact reference, then highlight or quote
search). Any other card with a recorded location (document path plus page, or a video/audio
time) opens that source there. The location is read from the card itself, its
``data_dock.provenance`` (Data Select captures) or ``image_ref`` (image cards).

Offered three ways: right-click "📍 Jump to Source", the card's jump button, and a
double-click on a chart card that has no data attached.
"""
from __future__ import annotations

from PySide6.QtCore import QTimer
from gui.icons import with_icon

PAGE_JUMP_DELAY_MS = 75   # let the viewer load the document before turning the page


def source_location(node):
    """{"path", "page", "timestamp", "source_id", "source_type"} or None when the card has no source."""
    props = dict(getattr(node, "entity_properties", None) or {})
    provenance = (props.get("data_dock") or {}).get("provenance") or {}
    path = (getattr(node, "pdf_path", None) or props.get("source_path") or props.get("pdf_path")
            or provenance.get("source_path") or provenance.get("pdf_path") or props.get("image_ref") or "")
    if not path:
        return None
    page = getattr(node, "page_num", None)
    if page is None:
        page = provenance.get("page_number")
    timestamp = props.get("timestamp")
    return {"path": path, "page": page, "timestamp": timestamp,
            "source_id": getattr(node, "source_id", None) or props.get("source_id") or provenance.get("source_id") or None,
            "source_type": props.get("source_type") or provenance.get("source_type") or ""}


def _precise(node) -> bool:
    """Quotes and highlights: the existing jump finds the exact passage."""
    props = getattr(node, "entity_properties", None) or {}
    quote = node.quote_text() if hasattr(node, "quote_text") else getattr(node, "quote", "")
    return bool(getattr(node, "highlight_id", None) or (quote or "").strip() or props.get("artifact_id")
                or props.get("primary_evidence_id"))


def can_jump(node) -> bool:
    return _precise(node) or source_location(node) is not None


def jump(view, node) -> bool:
    """Open the card's source; returns False when there is nowhere to go."""
    if node is None:
        return False
    if _precise(node):
        view._jump_to_node_source(node)
        return True
    location = source_location(node)
    if location is None:
        return False
    open_location(view._ctx, location)
    return True


def open_location(ctx, location):
    from core.events.domains.document_events import DocumentIntent, DocumentPayload
    path, page = location["path"], location.get("page")
    timestamp = location.get("timestamp")
    ctx.bus.document_action_requested.emit(DocumentIntent.OPEN, DocumentPayload(
        path=path, source_id=location.get("source_id"),
        timestamp=float(timestamp) if timestamp is not None else None))
    viewer = getattr(ctx, "viewer", None)
    if timestamp is None and page is not None and viewer is not None and hasattr(viewer, "jump_to_page"):
        QTimer.singleShot(PAGE_JUMP_DELAY_MS, lambda: viewer.jump_to_page(int(page)))


def add_menu_items(menu, view, node):
    if not can_jump(node):
        return None
    action = with_icon(menu.addAction("Jump to Source"), "location")
    location = source_location(node)
    where = ""
    if location and location.get("timestamp") is not None:
        seconds = int(float(location["timestamp"]))
        where = f" at {seconds // 60}:{seconds % 60:02d}"
    elif location and location.get("page") is not None:
        where = f", page {int(location['page']) + 1}"
    action.setToolTip(f"Open the source this card came from{where}.")
    action.triggered.connect(lambda _=False: jump(view, node))
    return action
