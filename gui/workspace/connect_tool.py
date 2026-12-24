"""Connect tool: drag from one card to another to connect them.

* Toolbar **🔗 Connect** (KeySpec ``workspace.connect_tool``) turns the tool on. While it
  is on, a left-drag from a card draws a live arrow that snaps to the card under the
  cursor; releasing on a card opens Smart connect (``type_pickers.finish_connection``),
  which makes one edge behind one undo checkpoint. Card dragging and panning are paused
  only while the tool is on (middle-button panning still works); the cursor is a cross
  and the button stays pressed.
* **Alt+drag from a card's edge** makes one connection without turning the tool on
  (Alt+drag elsewhere still pans, as before).
* **Esc** or releasing on empty canvas cancels: no edge and no undo entry.
* The old way stays: select a card, then right-click another → Connect to Selected Node.
"""
from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QLineF, QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPen, QPolygonF

from gui.workspace.workspace_widgets import GhostLineItem

EDGE_BAND = 10.0  # px inside a card's border where Alt+drag starts a connection
ARROW = 12.0


class _LiveArrow(GhostLineItem):
    """The suggestion line, reused as the live arrow: not clickable, drawn on top, with a head."""

    def __init__(self, start: QPointF, source_id: str, view, color: QColor):
        super().__init__(start.x(), start.y(), start.x(), start.y(), source_id, "", 0.0, view)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(10_000)
        self.color = color
        self.snapped = False
        self._restyle()

    def _restyle(self):
        pen = QPen(self.color, 2.5, Qt.PenStyle.SolidLine if self.snapped else Qt.PenStyle.DashLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        self.setPen(pen)

    def set_end(self, end: QPointF, snapped: bool):
        line = self.line()
        self.setLine(QLineF(line.p1(), end))
        if snapped != self.snapped:
            self.snapped = snapped
            self._restyle()

    def paint(self, painter, option, widget=None):
        super().paint(painter, option, widget)
        line = self.line()
        if line.length() < 4:
            return
        angle = math.atan2(line.dy(), line.dx())
        tip = line.p2()
        left = tip - QPointF(math.cos(angle - math.pi / 7) * ARROW, math.sin(angle - math.pi / 7) * ARROW)
        right = tip - QPointF(math.cos(angle + math.pi / 7) * ARROW, math.sin(angle + math.pi / 7) * ARROW)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(self.color))
        painter.drawPolygon(QPolygonF([tip, left, right]))

    def boundingRect(self):
        return super().boundingRect().adjusted(-ARROW, -ARROW, ARROW, ARROW)


def _accent(view) -> QColor:
    try:
        from gui.workspace.type_pickers import _theme
        return QColor(_theme(view).get("success") or "#00cc66")
    except Exception:
        return QColor("#00cc66")


class ConnectTool:
    def __init__(self, view):
        self.view = view
        self.enabled = False
        self.button = None
        self.source = None
        self.arrow: Optional[_LiveArrow] = None
        self.one_off = False

    @classmethod
    def for_view(cls, view) -> "ConnectTool":
        tool = getattr(view, "_connect_tool", None)
        if tool is None:
            tool = cls(view)
            view._connect_tool = tool
        return tool

    # ------------------------------------------------------------------ state
    def toggle(self) -> None:
        self.set_enabled(not self.enabled)

    def set_enabled(self, on: bool) -> None:
        self.cancel()
        self.enabled = bool(on)
        view = self.view
        from PySide6.QtWidgets import QGraphicsView
        view.setDragMode(QGraphicsView.DragMode.NoDrag if self.enabled else QGraphicsView.DragMode.ScrollHandDrag)
        if self.enabled:
            view.viewport().setCursor(Qt.CursorShape.CrossCursor)
        else:
            view.viewport().unsetCursor()
        if self.button is not None and self.button.isChecked() != self.enabled:
            self.button.setChecked(self.enabled)
        bus = getattr(view, "bus", None)
        if bus is not None and hasattr(bus, "status_message_requested"):
            bus.status_message_requested.emit(
                "Connect tool on: drag from one card to another. Esc turns it off." if self.enabled
                else "Connect tool off.", 4000)

    @property
    def dragging(self) -> bool:
        return self.source is not None

    # ------------------------------------------------------------- hit tests
    def node_at(self, view_pos, exclude=None):
        from gui.workspace.workspace_items import Node
        for item in self.view.items(view_pos):
            if item is self.arrow:
                continue
            while item is not None and not isinstance(item, Node):
                item = item.parentItem()
            if item is not None and item is not exclude:
                return item
        return None

    @staticmethod
    def on_card_edge(node, scene_pos) -> bool:
        local = node.mapFromScene(scene_pos)
        rect = node.boundingRect()
        if not rect.contains(local):
            return False
        inner = rect.adjusted(EDGE_BAND, EDGE_BAND, -EDGE_BAND, -EDGE_BAND)
        return not inner.contains(local)

    # ----------------------------------------------------------------- mouse
    def press(self, event) -> bool:
        """True when the tool used the press (the view then does nothing else with it)."""
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        view_pos = event.position().toPoint()
        node = self.node_at(view_pos)
        alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        if not self.enabled:
            if not (alt and node is not None and self.on_card_edge(node, self.view.mapToScene(view_pos))):
                return False
            self.one_off = True
        if node is None:
            event.accept()
            return True  # tool on: a press on empty canvas neither pans nor rubber-bands
        self.begin(node)
        event.accept()
        return True

    def begin(self, node) -> None:
        self.cancel()
        self.source = node
        self.arrow = _LiveArrow(node.sceneBoundingRect().center(), node.node_id, self.view, _accent(self.view))
        self.view.scene_obj.addItem(self.arrow)

    def move(self, event) -> bool:
        if not self.dragging:
            return False
        self.drag_to(event.position().toPoint())
        event.accept()
        return True

    def drag_to(self, view_pos) -> None:
        target = self.node_at(view_pos, exclude=self.source)
        end = target.sceneBoundingRect().center() if target is not None else self.view.mapToScene(view_pos)
        if self.arrow is not None:
            self.arrow.set_end(QPointF(end), target is not None)

    def release(self, event) -> bool:
        if not self.dragging:
            if self.enabled and event.button() == Qt.MouseButton.LeftButton:
                event.accept()
                return True  # keep panning paused: the view's release would switch it back on
            return False
        self.drop_at(event.position().toPoint())
        event.accept()
        return True

    def drop_at(self, view_pos):
        """Finish on the card under ``view_pos`` (Smart connect), or cancel on empty canvas."""
        source, target = self.source, self.node_at(view_pos, exclude=self.source)
        self._remove_arrow()
        self.source, self.one_off = None, False
        if target is None or source is None:
            return None
        from gui.workspace import type_pickers
        self.view.connecting_node = source
        return type_pickers.finish_connection(self.view, target)

    # ---------------------------------------------------------------- cancel
    def cancel(self) -> bool:
        """Drop a drag in progress; True when there was one."""
        had = self.dragging
        self._remove_arrow()
        self.source, self.one_off = None, False
        return had

    def escape(self) -> bool:
        """Esc: cancel the drag, else turn the tool off. True when Esc was used."""
        if self.cancel():
            return True
        if self.enabled:
            self.set_enabled(False)
            return True
        return False

    def _remove_arrow(self) -> None:
        if self.arrow is not None:
            scene = self.arrow.scene()
            if scene is not None:
                scene.removeItem(self.arrow)
            self.arrow = None
