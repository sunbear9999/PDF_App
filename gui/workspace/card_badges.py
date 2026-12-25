"""Metric badges on workspace cards: which to show, their text, layout, paint and tooltip.

Badge keys, labels and colour roles come from ``core.ontology.rollup_contract`` so the
card always shows exactly what the rollup engine computed. Unknown values hide the
badge; nothing is ever shown as "?".
"""
from __future__ import annotations

import html

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QPainter, QPen

from core.evaluation.score_record import short_text as score_text
from core.models.ontology_model import EntityType
from core.ontology import rollup_contract as C
from gui.theme.fonts import bold_font

MENTIONS_KEY = "source_count"  # kept: the click handler opens project-wide mentions
NAMED_ENTITY_TYPES = {EntityType.PERSON_ORG.value, EntityType.CONCEPT.value, EntityType.LANGUAGE.value}
BAND_HEIGHT = 22
BADGE_HEIGHT = 18
BAR_W = 16
_ROLE_BY_KEY = {key: role for key, _label, role in C.BADGES}


def _metrics(node):
    return (getattr(node, "entity_properties", {}) or {}).get("computed_metrics") or {}


def format_metric_value(key, value):
    if key == C.METRIC_CONFIDENCE:
        try:
            return f"{int(round(float(value) * 100))}%"
        except (TypeError, ValueError):
            return str(value)
    return str(value)


def collect_badges(node, blueprint):
    badges = []
    for block in getattr(blueprint, "render_blocks", []) or []:
        if block.block_type != "metric_badge":
            continue
        value = node._resolve_display_source(block.source)
        if value in (None, "", [], {}):
            continue
        key = block.source.split(".", 1)[1] if "." in block.source else block.source
        if key in HIDE_WHEN_ZERO and not value:
            continue
        labels = node.entity_properties.get("computed_metric_labels") or {}
        badge = {"key": key, "label": block.label or labels.get(key) or key,
                 "value": score_text(node.entity_properties) if key == "source_score" else format_metric_value(key, value), "role": _ROLE_BY_KEY.get(key, "badge_neutral")}
        if key == C.METRIC_CONFIDENCE:
            # A word plus a small bar; the exact number lives in the tooltip.
            word = C.confidence_band(value)
            if not word:
                continue
            badge.update(label="", value=word, bar=C.as_unit(value, 0.0))
        badges.append(badge)
    if getattr(node, "entity_type", "") in NAMED_ENTITY_TYPES:
        live = node.entity_properties.get("_live_source_count")
        badges.append({"key": MENTIONS_KEY, "label": "Mentions", "value": "find" if live is None else str(live),
                       "role": "badge_neutral", "clickable": True})
    return badges


MAX_ROWS = 2
# Counts that say nothing at zero (For/Against at zero still inform a claim).
HIDE_WHEN_ZERO = {C.METRIC_CRITIQUE, C.METRIC_GAPS, C.METRIC_REBUTTALS, "unresolved_critiques"}


def band_height(badges, width=None, margin=8):
    """One row per line of badges (at most ``MAX_ROWS``); 0 when there are none."""
    if not badges:
        return 0
    if width is None:
        return BAND_HEIGHT
    rows = layout_badges(badges, width, margin, 0)
    lines = len({round(row["rect"].top()) for row in rows}) or 1
    return BAND_HEIGHT + (lines - 1) * (BADGE_HEIGHT + 3)


def layout_badges(badges, width, margin, y_offset):
    if not badges:
        return []
    metrics = QFontMetrics(bold_font(8))
    x, y, rows = margin, y_offset + 2, []
    for badge in badges:
        text = f"{badge['label']} {badge['value']}".strip()
        bar_w = BAR_W + 4 if badge.get("bar") is not None else 0
        badge_w = min(max(42, metrics.horizontalAdvance(text) + 22 + bar_w), max(42, width - (margin * 2)))
        if x + badge_w > width - margin and x > margin:
            if y + BADGE_HEIGHT + 3 >= y_offset + 2 + MAX_ROWS * (BADGE_HEIGHT + 3):
                break
            x, y = margin, y + BADGE_HEIGHT + 3
        rows.append({"rect": QRectF(x, y, badge_w, BADGE_HEIGHT), "text": text, "key": badge["key"],
                     "role": badge.get("role", "badge_neutral"), "bar": badge.get("bar")})
        x += badge_w + 5
    return rows


def _role_color(role):
    try:
        from gui.theme.theme import ThemeManager
        theme = ThemeManager().get_theme() or {}
    except Exception:
        theme = {}
    return QColor(theme.get(role) or C.BADGE_FALLBACK_COLORS.get(role) or C.BADGE_FALLBACK_COLORS["badge_neutral"])


def paint_badges(painter, rows, text_color):
    if not rows:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setFont(bold_font(8))
    for badge in rows:
        rect = badge["rect"]
        painter.setPen(QPen(QColor(255, 255, 255, 70), 1))
        painter.setBrush(QBrush(QColor(0, 0, 0, 80)))
        painter.drawRoundedRect(rect, 5, 5)
        accent = _role_color(badge.get("role", "badge_neutral"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(accent))
        painter.drawEllipse(QRectF(rect.left() + 5, rect.center().y() - 3, 6, 6))
        right = 5
        if badge.get("bar") is not None:
            right = BAR_W + 8
            track = QRectF(rect.right() - BAR_W - 5, rect.center().y() - 2, BAR_W, 4)
            painter.setBrush(QBrush(QColor(255, 255, 255, 60)))
            painter.drawRoundedRect(track, 2, 2)
            painter.setBrush(QBrush(_role_color("badge_for")))
            painter.drawRoundedRect(QRectF(track.left(), track.top(), track.width() * badge["bar"], 4), 2, 2)
        painter.setPen(QPen(text_color))
        painter.drawText(rect.adjusted(12, 0, -right, 0), Qt.AlignmentFlag.AlignCenter, badge["text"])
    painter.restore()


def tooltip_for(node, key):
    """Per-source breakdown and inherited paths for an evidence badge, as rich text."""
    metrics = _metrics(node)
    if key == MENTIONS_KEY:
        return "Click to find every mention of this name across the project."
    if key == "source_score":
        return ("Share of the checks on the file itself that were met: details, bibliography, DOI. Not a grade. "
                "Right-click the source for its evaluation, including retraction notices.")
    if key == C.METRIC_CONFIDENCE:
        band = metrics.get(C.METRIC_CONFIDENCE_BAND) or ""
        value = C.as_unit(metrics.get(C.METRIC_CONFIDENCE), None)
        exact = f"{int(round(value * 100))}%" if value is not None else "unknown"
        return f"Confidence {band or 'unknown'}: {exact}, calculated from connected evidence."
    breakdown = metrics.get(C.METRIC_BREAKDOWN) or {}
    rows = breakdown.get("sources") or {}
    if not rows and not any((breakdown.get("unlinked") or {}).values()):
        return ""
    lines = ["<b>Evidence by source</b><table cellspacing='4'><tr><th align='left'>Source</th>"
             "<th>For</th><th>Against</th><th>Critique</th></tr>"]
    for row in sorted(rows.values(), key=lambda r: -(r["for"] + r["against"] + r["critique"])):
        lines.append(f"<tr><td>{html.escape(row['label'])}</td><td align='center'>{row['for']}</td>"
                     f"<td align='center'>{row['against']}</td><td align='center'>{row['critique']}</td></tr>")
    unlinked = breakdown.get("unlinked") or {}
    if any(unlinked.values()):
        lines.append(f"<tr><td><i>No source</i></td><td align='center'>{unlinked.get('for', 0)}</td>"
                     f"<td align='center'>{unlinked.get('against', 0)}</td><td align='center'>{unlinked.get('critique', 0)}</td></tr>")
    lines.append("</table>")
    for via in metrics.get(C.METRIC_VIA) or []:
        lines.append(f"<br>{via['for']} for · {via['against']} against via <i>{html.escape(via['label'] or 'a connected node')}</i>")
    return "".join(lines)
