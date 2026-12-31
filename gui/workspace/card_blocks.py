"""The detail band on workspace cards and the zoom level of detail.

The band sits between the metric badges and the card text. It draws the render blocks a
blueprint declares beyond plain badges: a for/against balance bar, a progress bar, chips
(role, status, source, assumptions, suggested status, superseded), a benchmark headline,
an image thumbnail and a short section outline. Values come from the rollup metrics and
the node's own properties; a block with no value is hidden, never shown as "?".

Level of detail follows the view's zoom: below ``COMPACT_ZOOM`` a card keeps its title and
one summary block; below ``MINIMAL_ZOOM`` only its colour and type. Hovering a card shows
everything again.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QPainter, QPen, QPixmap

from core.ontology import rollup_contract as C
from core.ontology.core_entities_v2 import benchmark_headline, benchmark_is_better
from gui.theme.fonts import bold_font, ui_font

COMPACT_ZOOM = 0.6
MINIMAL_ZOOM = 0.35
LOD_FULL, LOD_COMPACT, LOD_MINIMAL = 0, 1, 2
BAR_H = 6
CHIP_H = 16
LINE_H = 14
IMAGE_H = 120
IMAGE_W = 264
OUTLINE_LINES = 4
SUMMARY_TYPES = ("balance_bar", "progress", "headline")
_PIXMAPS = {}


def _metrics(node):
    return (getattr(node, "entity_properties", {}) or {}).get("computed_metrics") or {}


def _props(node):
    return getattr(node, "entity_properties", {}) or {}


def _humanize(value):
    return str(value).replace("_", " ").strip().capitalize()


def _source_chip(node):
    props = _props(node)
    title = props.get("source_title") or props.get("source_label") or ""
    if not title and getattr(node, "pdf_path", None):
        title = os.path.splitext(os.path.basename(str(node.pdf_path)))[0]
    if not title:
        return ""
    page = props.get("page_number")
    if page in (None, "") and isinstance(getattr(node, "page_num", None), int):
        page = node.page_num + 1  # page_num is zero-based
    title = title if len(title) <= 28 else title[:27] + "…"
    return f"{title} p. {page}" if page not in (None, "") else title


def corroboration_text(metrics):
    """How many documents support the claim: a separate fact from how strong the evidence is."""
    count = metrics.get(C.METRIC_SUPPORTING_SOURCES) or 0
    if not count:
        return "", ""
    if count >= C.CORROBORATED_AT:
        return f"{count} sources support", "badge_for"
    only = (metrics.get(C.METRIC_SOURCES) or 0) <= 1
    return f"1 {'source' if only else 'supporting source'} · not corroborated", "badge_gap"


def corroboration_tip(node):
    from gui.workspace.card_badges import tooltip_for
    return (tooltip_for(node, C.METRIC_SOURCES) + "<br>Several findings from one source are not independent of each other. "
            "Strength says how strong the connected evidence is; this says how many sources agree.")


def _chip_text(node, block):
    metrics, props, key = _metrics(node), _props(node), block.id
    source = block.source
    if source == "source":
        return _source_chip(node), "badge_neutral"
    value = metrics.get(source.split(".", 1)[1]) if source.startswith("metrics.") else (
        props.get(source.split(".", 1)[1]) if source.startswith("properties.") else None)
    if source.endswith(C.METRIC_SUPPORTING_SOURCES):
        return corroboration_text(metrics)
    if source.endswith(C.METRIC_ASSUMPTIONS):
        if not value:
            return "", ""
        violated, unverified = metrics.get(C.METRIC_VIOLATED) or 0, metrics.get(C.METRIC_UNVERIFIED) or 0
        if violated:
            return f"Assumes {value} · {violated} violated", "badge_against"
        return (f"Assumes {value} · {unverified} unverified" if unverified else f"Assumes {value}"), "badge_neutral"
    if source.endswith(C.METRIC_SUGGESTED_STATUS):
        current = str(props.get("epistemic_status") or "")
        return ("", "") if not value or value == current else (f"Suggested: {_humanize(value)}", "badge_gap")
    if source.endswith(C.METRIC_SUPERSEDED_BY):
        return (f"Superseded by {value}", "badge_against") if value else ("", "")
    if source.endswith(C.METRIC_STALE):
        return (f"Stale · newer: {value}", "badge_gap") if value else ("", "")
    if key == "role":
        return ("", "") if value in (None, "", "claim") else (_humanize(value), "badge_neutral")
    if key == "resolved":
        return ("Resolved", "badge_for") if value else ("Open", "badge_gap")
    if source.endswith(C.METRIC_ASSUMPTION_STATUS):
        role = {"violated": "badge_against", "supported": "badge_for"}.get(str(value), "badge_neutral")
        return (_humanize(value), role) if value else ("", "")
    if value in (None, "", [], {}):
        return "", ""
    label = f"{block.label} " if key in {"followups"} else ""
    return f"{label}{_humanize(value) if isinstance(value, str) and '/' not in value else value}", "badge_neutral"


def _image(path):
    if not path or not os.path.isfile(str(path)):
        return None
    cached = _PIXMAPS.get(path)
    if cached is None:
        pixmap = QPixmap(str(path))
        cached = pixmap.scaled(IMAGE_W, IMAGE_H, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation) if not pixmap.isNull() else False
        _PIXMAPS[path] = cached
    return cached or None


def collect(node, blueprint):
    """Detail rows a card can show, in blueprint order: dicts with ``type`` and data."""
    rows = []
    metrics, props = _metrics(node), _props(node)
    for block in getattr(blueprint, "render_blocks", []) or []:
        kind = block.block_type
        if kind == "balance_bar":
            pro, con = metrics.get(C.METRIC_FOR) or 0, metrics.get(C.METRIC_AGAINST) or 0
            crit = metrics.get(C.METRIC_CRITIQUE) or 0
            if pro or con or crit:
                rows.append({"type": kind, "parts": [(pro, "badge_for"), (con, "badge_against"), (crit, "badge_critique")],
                             "tip": f"{pro} for · {con} against · {crit} critiques"})
        elif kind == "progress":
            value = metrics.get(block.source.split(".", 1)[1])
            if value is not None:
                rows.append({"type": kind, "value": max(0.0, min(1.0, float(value))), "label": block.label,
                             "tip": f"{block.label} {int(round(float(value) * 100))}%"})
        elif kind == "chip":
            text, role = _chip_text(node, block)
            if text:
                tip = corroboration_tip(node) if block.source.endswith(C.METRIC_SUPPORTING_SOURCES) else block.label
                rows.append({"type": kind, "text": text, "role": role, "tip": tip})
        elif kind == "headline":
            text = benchmark_headline(props)
            if text:
                better = benchmark_is_better(props)
                role = "badge_neutral" if better is None else ("badge_for" if better else "badge_against")
                rows.append({"type": kind, "text": text, "role": role, "tip": props.get("comparator") or ""})
        elif kind == "image":
            pixmap = _image(props.get(block.source.split(".", 1)[1]))
            if pixmap is not None:
                rows.append({"type": kind, "pixmap": pixmap, "tip": props.get("caption") or ""})
        elif kind == "outline":
            items = metrics.get(C.METRIC_OUTLINE) or []
            if items:
                lines = [f"{i + 1}. {row.get('label', '')}" for i, row in enumerate(items[:OUTLINE_LINES])]
                if len(items) > OUTLINE_LINES:
                    lines.append(f"… {len(items) - OUTLINE_LINES} more")
                rows.append({"type": kind, "lines": lines, "tip": "Outline from Synthesizes connections"})
    from gui.workspace.mention_expansion import card_actions
    for text, action, role in card_actions(node):
        rows.append({"type": "chip", "text": text, "role": role, "action": action, "tip": text})
    return rows


def visible_rows(node, rows):
    """Rows for the node's current level of detail; hovering shows everything."""
    lod = LOD_FULL if getattr(node, "is_hovered", False) else getattr(node, "card_lod", LOD_FULL)
    if lod == LOD_MINIMAL:
        return []
    if lod == LOD_COMPACT:
        summary = [row for row in rows if row["type"] in SUMMARY_TYPES]
        return summary[:1]
    return rows


def _row_height(row, width):
    kind = row["type"]
    if kind in ("balance_bar", "progress"):
        return BAR_H + 4
    if kind == "image":
        return row["pixmap"].height() + 4
    if kind == "outline":
        return LINE_H * len(row["lines"]) + 4
    if kind == "headline":
        return LINE_H + 6
    return 0  # chips flow together; measured in layout


def layout(rows, width, margin, y_offset):
    """Place rows; returns (placed rows with rects, total height)."""
    if not rows:
        return [], 0
    font = QFontMetrics(bold_font(7))
    usable = max(20, width - margin * 2)
    y, x, placed, chip_line = y_offset + 2, margin, [], False
    for row in rows:
        if row["type"] == "chip":
            chip_w = min(usable, font.horizontalAdvance(row["text"]) + 12)
            if chip_line and x + chip_w > margin + usable:
                y, x = y + CHIP_H + 3, margin
            placed.append({**row, "rect": QRectF(x, y, chip_w, CHIP_H)})
            x, chip_line = x + chip_w + 4, True
            continue
        if chip_line:
            y, x, chip_line = y + CHIP_H + 3, margin, False
        height = _row_height(row, usable)
        placed.append({**row, "rect": QRectF(margin, y, usable, height)})
        y += height + 2
    if chip_line:
        y += CHIP_H + 3
    return placed, max(0, y - y_offset)


def measure(rows, width, margin=8):
    return layout(rows, width, margin, 0)[1]


def _color(role):
    from gui.workspace.card_badges import _role_color
    return _role_color(role)


def paint(painter, placed, text_color):
    if not placed:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    for row in placed:
        rect, kind = row["rect"], row["type"]
        if kind == "balance_bar":
            total = sum(count for count, _ in row["parts"]) or 1
            x, bar = rect.left(), QRectF(rect.left(), rect.top() + 2, rect.width(), BAR_H)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(0, 0, 0, 60)))
            painter.drawRoundedRect(bar, 3, 3)
            for count, role in row["parts"]:
                if count:
                    w = bar.width() * count / total
                    painter.setBrush(QBrush(_color(role)))
                    painter.drawRect(QRectF(x, bar.top(), w, BAR_H))
                    x += w
        elif kind == "progress":
            bar = QRectF(rect.left(), rect.top() + 2, rect.width(), BAR_H)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(0, 0, 0, 60)))
            painter.drawRoundedRect(bar, 3, 3)
            painter.setBrush(QBrush(_color("badge_for")))
            painter.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * row["value"], BAR_H), 3, 3)
        elif kind == "chip":
            accent = _color(row.get("role") or "badge_neutral")
            painter.setPen(QPen(accent, 1))
            painter.setBrush(QBrush(QColor(0, 0, 0, 70)))
            painter.drawRoundedRect(rect, 7, 7)
            painter.setPen(QPen(text_color))
            painter.setFont(bold_font(7))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, row["text"])
        elif kind == "headline":
            painter.setPen(QPen(_color(row.get("role") or "badge_neutral") if row.get("role") != "badge_neutral" else text_color))
            painter.setFont(bold_font(10))
            painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, row["text"])
        elif kind == "image":
            pixmap = row["pixmap"]
            painter.drawPixmap(int(rect.left()), int(rect.top() + 2), pixmap)
        elif kind == "outline":
            painter.setPen(QPen(text_color))
            painter.setFont(ui_font(8))
            for i, line in enumerate(row["lines"]):
                painter.drawText(QRectF(rect.left(), rect.top() + i * LINE_H, rect.width(), LINE_H),
                                 Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
    painter.restore()


def action_at(placed, pos):
    """The action id of a clickable chip under ``pos`` (preview Keep/Dismiss), else None."""
    for row in placed or []:
        if row.get("action") and row["rect"].contains(pos):
            return row["action"]
    return None


def paint_preview_frame(painter, node):
    """A dashed outline marks preview cards until they are kept."""
    if not (getattr(node, "entity_state", {}) or {}).get("preview"):
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(255, 255, 255, 170), 2, Qt.PenStyle.DashLine)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(node.rect().adjusted(2, 2, -2, -2), 6, 6)
    painter.restore()


def tooltip_at(placed, pos):
    for row in placed or []:
        if row["rect"].contains(pos):
            return row.get("tip") or ""
    return None


def lod_for_zoom(zoom):
    if zoom < MINIMAL_ZOOM:
        return LOD_MINIMAL
    if zoom < COMPACT_ZOOM:
        return LOD_COMPACT
    return LOD_FULL


def apply_lod(view):
    """Set every card's level of detail from the view's zoom; acts only when the band changes."""
    try:
        zoom = view.transform().m11()
    except Exception:
        return
    lod = lod_for_zoom(zoom)
    if getattr(view, "_card_lod", LOD_FULL) == lod:
        return
    view._card_lod = lod
    for node in list(getattr(view, "nodes", {}).values()):
        node.card_lod = lod
        try:
            node.refresh_layout()
            node.update()
        except RuntimeError:
            continue
    from gui.workspace import edge_style
    for edge in list(getattr(view, "edges", []) or []):
        edge_style.apply(edge, zoom=zoom)
