"""Row painting for the To-do tree: checkbox, status, title, progress, due, priority, pills.

Colours come from the widget palette (theme-aware). Clicking the checkbox square emits
``toggle_requested(item_id)``; the dock decides what a toggle means.
"""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QPalette
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from gui.docks.todo.todo_model import ROLE_DATA, ROLE_FLAT, ROLE_KIND, ROLE_PROGRESS

CHECK_W = 22
ROW_H = 24
PAD = 6
GLYPH = {"todo": "☐", "ongoing": "▶", "waiting": "⏸", "done": "☑", "dropped": "☒"}


class TodoDelegate(QStyledItemDelegate):
    toggle_requested = Signal(str)

    def __init__(self, view) -> None:
        super().__init__(view)
        self.view = view

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), ROW_H)

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        kind = index.data(ROLE_KIND)
        painter.save()
        try:
            if kind == "group":
                self._paint_group(painter, option, index)
            elif kind == "fold":
                self._paint_text(painter, option, option.rect.adjusted(PAD, 0, 0, 0), index.data(),
                                 QPalette.ColorRole.PlaceholderText, italic=True)
            else:
                self._paint_item(painter, option, index)
        finally:
            painter.restore()

    # ----------------------------------------------------------------- parts
    def _paint_group(self, painter, option, index):
        group = index.data(ROLE_DATA) or {}
        title = f"{group.get('icon') or ''} {group.get('title') or ''}".strip()
        count = f"  ({group.get('open_count', 0)} open)"
        font = QFont(option.font)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(option.palette.color(QPalette.ColorRole.Text))
        rect = option.rect.adjusted(PAD, 0, -PAD, 0)
        painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)
        width = QFontMetrics(font).horizontalAdvance(title)
        painter.setFont(option.font)
        painter.setPen(option.palette.color(QPalette.ColorRole.PlaceholderText))
        painter.drawText(rect.adjusted(width, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, count)

    def _paint_item(self, painter, option, index):
        row = index.data(ROLE_DATA) or {}
        status = row.get("status") or "todo"
        closed = status in ("done", "dropped")
        rect = option.rect
        check = self.check_rect(rect)
        painter.setPen(option.palette.color(
            QPalette.ColorRole.Highlight if status == "ongoing" else QPalette.ColorRole.Text))
        painter.drawText(check, Qt.AlignmentFlag.AlignCenter, GLYPH.get(status, "☐"))
        badges = self._badges(row, index, option)
        right = rect.right() - PAD
        for text, role in reversed(badges):
            width = QFontMetrics(option.font).horizontalAdvance(text) + 10
            box = QRect(right - width, rect.top() + 3, width, rect.height() - 6)
            if role == "pill":
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(option.palette.color(QPalette.ColorRole.AlternateBase))
                painter.drawRoundedRect(box, 6, 6)
                role = QPalette.ColorRole.Text
            painter.setPen(option.palette.color(role))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            right -= width + 4
        title_rect = QRect(check.right() + 4, rect.top(), max(0, right - check.right() - 8), rect.height())
        role = QPalette.ColorRole.PlaceholderText if closed else QPalette.ColorRole.Text
        self._paint_text(painter, option, title_rect, row.get("title") or "", role, strike=closed)

    def _badges(self, row, index, option):
        badges = []
        if index.data(ROLE_FLAT) and row.get("group_title"):
            badges.append((f"{row.get('group_icon') or ''} {row['group_title']}".strip(), "pill"))
        suggestion = row.get("suggestion") or {}
        if suggestion.get("reason") and row.get("status") not in ("done", "dropped"):
            badges.append(("✓ looks done", QPalette.ColorRole.Link))
        progress = index.data(ROLE_PROGRESS)
        if progress:
            badges.append((f"{progress[0]}/{progress[1]}", QPalette.ColorRole.PlaceholderText))
        if row.get("priority"):
            badges.append(("!" * int(row["priority"]), QPalette.ColorRole.Highlight))
        if row.get("due"):
            overdue = row["due"] < date.today().isoformat() and row.get("status") not in ("done", "dropped")
            badges.append((f"due {row['due'][5:]}",
                           QPalette.ColorRole.Highlight if overdue else QPalette.ColorRole.PlaceholderText))
        if row.get("status") == "waiting" and row.get("status_reason"):
            badges.append((f"⏸ {row['status_reason'][:24]}", QPalette.ColorRole.PlaceholderText))
        if (row.get("link") or {}).get("ref"):
            badges.append(("↗", QPalette.ColorRole.PlaceholderText))
        return badges

    @staticmethod
    def _paint_text(painter, option, rect, text, role, *, strike=False, italic=False):
        font = QFont(option.font)
        font.setStrikeOut(strike)
        font.setItalic(italic)
        painter.setFont(font)
        painter.setPen(option.palette.color(role))
        elided = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, rect.width())
        painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

    @staticmethod
    def check_rect(rect: QRect) -> QRect:
        return QRect(rect.left() + 2, rect.top(), CHECK_W, rect.height())

    def editorEvent(self, event, model, option, index):
        if (event.type() == QEvent.Type.MouseButtonRelease and index.data(ROLE_KIND) == "item"
                and self.check_rect(option.rect).contains(event.position().toPoint())):
            row = index.data(ROLE_DATA) or {}
            self.toggle_requested.emit(row.get("item_id", ""))
            return True
        return super().editorEvent(event, model, option, index)
