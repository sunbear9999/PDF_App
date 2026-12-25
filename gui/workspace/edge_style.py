"""How a workspace connection looks: width, dash, label or glyph, and its tooltip.

Line width follows the edge's strength (or confidence); ``line_style`` picks the dash.
Suggested Similar To links are faint and dashed until the user keeps them. The label pill
shows on hover, on selection, or when the view is zoomed in to ``LABEL_ZOOM``; otherwise a
small type glyph sits at the midpoint. The tooltip reads the edge as a sentence and adds
its description and strength in words.
"""
from __future__ import annotations

import html

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import QGraphicsItem

from core.models.ontology_model import RelationType
from core.ontology import rollup_contract as C
from gui.icons import draw, resolve
from gui.theme.fonts import bold_font

LABEL_ZOOM = 0.8
SIMILAR = RelationType.SIMILAR_TO.value
_DASHES = {"dash": Qt.PenStyle.DashLine, "dashed": Qt.PenStyle.DashLine, "dot": Qt.PenStyle.DotLine,
           "dotted": Qt.PenStyle.DotLine, "solid": Qt.PenStyle.SolidLine}
_STRENGTH_WORDS = ((0.7, "strong"), (0.4, "moderate"), (0.0, "weak"))


def is_suggestion(edge):
    return edge.relation_type == SIMILAR and not (edge.relation_state or {}).get("kept")


def strength(edge):
    props = edge.relation_properties or {}
    for key in ("strength", "confidence", "similarity_score"):
        if key in props:
            value = C.as_unit(props.get(key), None)
            if value is not None:
                return value
    return None


def strength_word(value):
    if value is None:
        return ""
    return next(word for threshold, word in _STRENGTH_WORDS if value >= threshold)


def pen_for(edge, selected=False):
    color = QColor(edge.base_color)
    width = float(edge.weight or 2)
    value = strength(edge)
    if value is not None and edge.relation_type != SIMILAR:
        width = max(1.0, width * (0.5 + value))
    style_key = str((edge.relation_properties or {}).get("line_style") or "solid").lower()
    style = _DASHES.get(style_key, Qt.PenStyle.SolidLine)
    if is_suggestion(edge):
        color.setAlpha(110)
        style = Qt.PenStyle.DashLine
    pen = QPen(color, width + (2 if selected else 0), style)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    return pen


def _title(node, limit=40):
    text = ""
    if node is not None:
        props = getattr(node, "entity_properties", {}) or {}
        text = props.get("title") or props.get("text") or getattr(node, "note", "") or getattr(node, "quote", "")
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def sentence(edge, registry=None):
    from core.ontology.connect_suggestions import sentence as fill
    blueprint = None
    try:
        if registry is not None:
            blueprint = registry.get_relation_blueprint(edge.relation_type)
    except Exception:
        blueprint = None
    a, b = _title(edge.source_node) or "this", _title(edge.dest_node) or "that"
    if blueprint is None:
        return f"{a} → {b}"
    return fill(blueprint, a, b)


def tooltip(edge, registry=None):
    lines = [f"<b>{html.escape(sentence(edge, registry))}</b>"]
    props = edge.relation_properties or {}
    description = str(props.get("description") or "").strip()
    if description:
        lines.append(html.escape(description))
    word = strength_word(strength(edge))
    if word and edge.relation_type != SIMILAR:
        lines.append(f"Strength: {word}")
    if is_suggestion(edge):
        lines.append("<i>Suggested link. Right-click to keep or dismiss it.</i>")
    return "<br>".join(lines)


def _registry(edge):
    for node in (edge.source_node, edge.dest_node):
        registry = getattr(node, "ontology_registry", None)
        if registry is not None:
            return registry
    return None


class _TypeGlyph(QGraphicsItem):
    """The relation's icon, or a plain character such as "?" or "≈" for relations without one."""
    SIZE = 16

    def __init__(self, edge):
        super().__init__(edge)
        self.glyph, self.color = "•", QColor("#888888")

    def show_glyph(self, glyph, color):
        self.glyph, self.color = glyph or "•", QColor(color)
        self.update()

    def boundingRect(self):
        return QRectF(0, 0, self.SIZE, self.SIZE)

    def paint(self, painter, _option, _widget=None):
        name = resolve(self.glyph)
        if name:
            draw(painter, self.boundingRect(), name, self.color)
            return
        painter.setFont(bold_font(11))
        painter.setPen(self.color)
        painter.drawText(self.boundingRect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextDontClip, self.glyph)


def _glyph_item(edge):
    item = getattr(edge, "_glyph_item", None)
    if item is None:
        item = _TypeGlyph(edge)
        item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        edge._glyph_item = item
    return item


def _view_zoom(edge):
    scene = edge.scene()
    views = scene.views() if scene is not None else []
    return views[0].transform().m11() if views else 1.0


def show_label(edge, zoom=None):
    zoom = _view_zoom(edge) if zoom is None else zoom
    return bool(getattr(edge, "is_hovered", False) or edge.isSelected() or zoom >= LABEL_ZOOM)


def place(edge):
    item = getattr(edge, "_glyph_item", None)
    if item is None:
        return
    mid = edge.line().center()
    rect = item.boundingRect()
    item.setPos(mid.x() - rect.width() / 2, mid.y() - rect.height() / 2)


def apply(edge, zoom=None, selected=None):
    """Refresh pen, label/glyph visibility and tooltip; cheap enough for every hover."""
    try:
        selected = edge.isSelected() if selected is None else selected
        edge.setPen(pen_for(edge, selected))
        labelled = show_label(edge, zoom) or selected
        edge.text_item.setVisible(labelled and bool((edge.label_text or "").strip()))
        glyph = str((edge.relation_properties or {}).get("icon") or "").strip()
        item = _glyph_item(edge)
        item.show_glyph(glyph, edge.base_color)
        item.setVisible(not labelled)
        place(edge)
        edge.setToolTip(tooltip(edge, _registry(edge)))
    except RuntimeError:
        return  # the item was deleted under us
