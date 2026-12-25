"""Result cards for the Reading list: reading ranges, recommended sources, matches per concept.

Cards only show what the service returned; "Info" expands the stored, deterministic
explanation inline (no dialog). Colours come from the palette (frames, progress bars
and disabled text roles), never fixed values.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QGroupBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QProgressBar,
                               QPushButton, QVBoxLayout, QWidget)
from gui.icons import with_icon

ARTIFACT_ROLE = Qt.ItemDataRole.UserRole


def _label(text: str, parent, *, bold: bool = False, wrap: bool = True) -> QLabel:
    label = QLabel(text, parent)
    label.setWordWrap(wrap)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if bold:
        font = label.font()
        font.setBold(True)
        label.setFont(font)
    return label


class ResultCard(QFrame):
    """Base card: focusable (so panel shortcuts act on it), Jump and Info buttons."""
    jump_requested = Signal(str)
    focused = Signal(object)
    add_requested = Signal(object, bool)   # the card's data, interactive (Shift+click opens the quick-add dialog)

    def __init__(self, data: Dict[str, Any], tips: Dict[str, str], parent=None) -> None:
        super().__init__(parent)
        self.data = data
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(8, 6, 8, 6)
        self.layout_.setSpacing(3)
        self.buttons = QHBoxLayout()
        self.jump = QPushButton("Jump", self)
        self.jump.setToolTip(tips.get("jump", "Open the source at this place."))
        self.jump.clicked.connect(self._jump)
        self.info_button = QPushButton("Info", self)
        self.info_button.setCheckable(True)
        self.info_button.setToolTip("Why this was suggested: the scores, thresholds and counts behind it.")
        self.info_button.toggled.connect(self._toggle_info)
        self.info = _label("\n".join(data.get("info") or []), self)
        self.info.setVisible(False)
        self.info.setForegroundRole(self.info.foregroundRole())

    def finish(self) -> None:
        self.buttons.addStretch(1)
        self.buttons.addWidget(self.info_button)
        self.buttons.addWidget(self.jump)
        self.layout_.addLayout(self.buttons)
        self.layout_.addWidget(self.info)

    def add_todo_button(self, tip: str) -> None:
        self.add = with_icon(QPushButton("Add to To-do", self), "todo")
        self.add.setToolTip(tip + "\nShift+click to choose the list or group and add a note.")
        self.add.clicked.connect(self._add)
        self.buttons.addWidget(self.add)

    def _add(self) -> None:
        from PySide6.QtWidgets import QApplication
        shift = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        self.add_requested.emit(self.data, shift)

    def _jump(self) -> None:
        if self.data.get("jump_artifact_id"):
            self.jump_requested.emit(self.data["jump_artifact_id"])

    def _toggle_info(self, shown: bool) -> None:
        self.info.setVisible(shown)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.focused.emit(self)

    def mousePressEvent(self, event) -> None:
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        super().mousePressEvent(event)


class RangeCard(ResultCard):
    def __init__(self, window: Dict[str, Any], terms: List[str], tips: Dict[str, str], parent=None) -> None:
        super().__init__(window, tips, parent)
        self.layout_.addWidget(_label(f"{window.get('place', '')} — {window.get('source_title', '')}", self, bold=True))
        covered = {int(t) for t in window.get("terms") or []}
        found = [term for i, term in enumerate(terms) if i in covered]
        missing = [term for i, term in enumerate(terms) if i not in covered]
        for name, words in (("check", found), ("close", missing)):
            if words:
                self.layout_.addWidget(with_icon(_label(("Found: " if name == "check" else "Not found: ") + ", ".join(words), self), name))
        detail = f"{window.get('coverage', '')} concepts · {window.get('hit_count', 0)} hits"
        if window.get("section"):
            detail += f" · {window['section']}"
        self.layout_.addWidget(_label(detail, self))
        bar = QProgressBar(self)
        bar.setRange(0, 100)
        bar.setValue(int(round(float(window.get("strength") or 0) * 100)))
        bar.setFormat(f"Strength {float(window.get('strength') or 0):.2f}")
        bar.setAccessibleName("Range strength")
        self.layout_.addWidget(bar)
        self.add_todo_button(tips.get("add_range", "Add this range to your To-do list under Passages to read."))
        self.finish()


class SourceCard(ResultCard):
    def __init__(self, rec: Dict[str, Any], terms: List[str], tips: Dict[str, str], parent=None) -> None:
        super().__init__(rec, tips, parent)
        title = rec.get("title") or rec.get("raw") or "Untitled work"
        self.layout_.addWidget(_label(title, self, bold=True))
        authors = ", ".join(str(a) for a in (rec.get("authors") or [])[:3])
        byline = " · ".join(part for part in (authors, str(rec.get("year") or ""), rec.get("doi") or "") if part)
        if byline:
            self.layout_.addWidget(_label(byline, self))
        badges = [f"matches {len(rec.get('terms') or [])}/{len(terms)}"]
        if rec.get("context_count"):
            badges.append(f"cited near hits ×{rec['context_count']}")
        if rec.get("title_terms"):
            badges.append("title match")
        badges.append(f"cited by {rec.get('citing_sources', 0)} source(s)")
        if rec.get("in_range"):
            badges.append("in a reading range")
        if rec.get("known"):
            badges.append(rec["known"])
        self.layout_.addWidget(_label(" · ".join(badges), self))
        self.add_todo_button(tips.get("add_to_find", "Add this work to your To-do list under Sources to find."))
        self.finish()


class MatchGroup(QGroupBox):
    """One concept's matches: matched entities, then hits by score. Double-click (or Enter) jumps."""
    jump_requested = Signal(str)

    def __init__(self, match: Dict[str, Any], place: Callable[[Dict[str, Any]], str], parent=None) -> None:
        scope = "any passage" if match.get("scope") == "general" else "entities"
        super().__init__(f"“{match.get('term', '')}” — {match.get('total', 0)} hits ({scope}, "
                         f"threshold {float(match.get('threshold') or 0):.2f})", parent)
        layout = QVBoxLayout(self)
        if match.get("unavailable"):
            layout.addWidget(_label(match["unavailable"], self))
        for entity in match.get("entities") or []:
            layout.addWidget(_label("• " + (entity.get("info") or entity.get("name", "")), self))
        self.list = QListWidget(self)
        self.list.setAccessibleName(f"Matches for {match.get('term', '')}")
        for hit in match.get("hits") or []:
            kind = "entity" if hit.get("kind") == "entity" else "passage"
            name = hit.get("entity_name") or hit.get("text") or ""
            item = QListWidgetItem(f"[{kind}] {place(hit)} · {float(hit.get('score') or 0):.2f} · {name[:120]}")
            item.setData(ARTIFACT_ROLE, hit.get("artifact_id"))
            item.setToolTip(hit.get("text") or "")
            self.list.addItem(item)
        if not self.list.count():
            layout.addWidget(_label("No matches in scope. Try a lower similarity, or tick General.", self))
        self.list.setVisible(self.list.count() > 0)
        self.list.setMaximumHeight(min(220, 24 * max(1, self.list.count()) + 8))
        self.list.itemActivated.connect(self._activated)
        layout.addWidget(self.list)

    def _activated(self, item: QListWidgetItem) -> None:
        identity = item.data(ARTIFACT_ROLE)
        if identity:
            self.jump_requested.emit(identity)


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()


def empty_label(text: str, parent: QWidget) -> QLabel:
    label = _label(text, parent)
    label.setForegroundRole(label.foregroundRole())
    label.setEnabled(False)            # palette's disabled text colour
    return label
