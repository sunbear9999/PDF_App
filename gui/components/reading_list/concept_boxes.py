"""Concept boxes for the Reading list: one row per term.

Each row has the term, a "General" tick box (unticked: match registered entities
only; ticked: match any passage by meaning), an optional per-term similarity
override, a ★ button that saves the term as a research focus, a ☐ button that puts it on
the To-do list under Concepts to explore, and a remove button.
"""
from __future__ import annotations

from typing import Any, Dict, List

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QDoubleSpinBox, QHBoxLayout, QLineEdit, QToolButton, QVBoxLayout,
                               QWidget)

from core.services.intelligence import similarity_defaults as defaults
from core.services.intelligence.reading_list.models import MAX_TERM_CHARS, MAX_TERMS, SCOPE_ENTITIES, SCOPE_GENERAL
from gui.icons import with_icon

GENERAL_TIP = ("Ticked: match any passage close in meaning to these words. "
               "Unticked: match only registered entities (names, aliases, and names close in meaning).")
OVERRIDE_TIP = "Similarity needed for this concept only. “Default” uses the slider below."


class ConceptRow(QWidget):
    removed = Signal(object)
    star_requested = Signal(str)
    todo_requested = Signal(str)
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.text = QLineEdit(self)
        self.text.setMaxLength(MAX_TERM_CHARS)
        self.text.setPlaceholderText("Concept, name or phrase, e.g. ranked-choice voting")
        self.text.setAccessibleName("Reading list concept")
        self.general = QCheckBox("General", self)
        self.general.setToolTip(GENERAL_TIP)
        self.override = QDoubleSpinBox(self)
        self.override.setRange(defaults.MIN - 0.01, defaults.MAX)
        self.override.setSingleStep(0.05)
        self.override.setDecimals(2)
        self.override.setSpecialValueText("Default")
        self.override.setValue(self.override.minimum())
        self.override.setToolTip(OVERRIDE_TIP)
        self.override.setAccessibleName("Similarity for this concept")
        self.star = QToolButton(self)
        with_icon(self.star, "focus", "")
        self.star.setToolTip("Save this concept as a research focus (★): it is listed first and can be loaded again.")
        self.todo = QToolButton(self)
        with_icon(self.todo, "todo", "")
        self.todo.setToolTip("Explore this concept later: add it to the To-do list under Concepts to explore, "
                             "with a button that runs the Reading List on it.")
        self.remove = QToolButton(self)
        with_icon(self.remove, "close", "")
        self.remove.setToolTip("Remove this concept.")
        for widget, stretch in ((self.text, 1), (self.general, 0), (self.override, 0), (self.star, 0), (self.todo, 0),
                                (self.remove, 0)):
            layout.addWidget(widget, stretch)
        self.remove.clicked.connect(self._remove)
        self.star.clicked.connect(self._star)
        self.todo.clicked.connect(lambda _=False: self.text.text().strip()
                                  and self.todo_requested.emit(self.text.text().strip()))
        self.text.textChanged.connect(self.changed)
        self.general.toggled.connect(self.changed)

    def _remove(self) -> None:
        self.removed.emit(self)

    def _star(self) -> None:
        if self.text.text().strip():
            self.star_requested.emit(self.text.text().strip())

    def value(self) -> Dict[str, Any]:
        threshold = self.override.value()
        return {"text": self.text.text().strip(), "scope": SCOPE_GENERAL if self.general.isChecked() else SCOPE_ENTITIES,
                "threshold": None if threshold < defaults.MIN else round(threshold, 2)}

    def set_value(self, value: Dict[str, Any]) -> None:
        self.text.setText(str(value.get("text") or ""))
        self.general.setChecked(value.get("scope") == SCOPE_GENERAL and self.general.isEnabled())
        threshold = value.get("threshold")
        self.override.setValue(float(threshold) if isinstance(threshold, (int, float)) else self.override.minimum())


class ConceptBoxes(QWidget):
    star_requested = Signal(str)
    todo_requested = Signal(str)
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rows: List[ConceptRow] = []
        self._general_reason = ""
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(2)
        self.add_row()

    def add_row(self, value: Dict[str, Any] | None = None) -> ConceptRow | None:
        if len(self.rows) >= MAX_TERMS:
            return None
        row = ConceptRow(self)
        row.removed.connect(self._remove)
        row.star_requested.connect(self.star_requested)
        row.todo_requested.connect(self.todo_requested)
        row.changed.connect(self.changed)
        self._apply_general(row)
        if value:
            row.set_value(value)
        self.layout_.addWidget(row)
        self.rows.append(row)
        row.text.setFocus()
        self.changed.emit()
        return row

    def _remove(self, row: ConceptRow) -> None:
        if row in self.rows:
            self.rows.remove(row)
            self.layout_.removeWidget(row)
            row.deleteLater()
        if not self.rows:
            self.add_row()
        self.changed.emit()

    def terms(self) -> List[Dict[str, Any]]:
        return [row.value() for row in self.rows if row.value()["text"]]

    def set_terms(self, terms: List[Dict[str, Any]]) -> None:
        for row in list(self.rows):
            self.rows.remove(row)
            self.layout_.removeWidget(row)
            row.deleteLater()
        for value in terms[:MAX_TERMS] or [{}]:
            self.add_row(value)

    def set_general_available(self, available: bool, reason: str = "") -> None:
        """Without the embedding model, General matching is off (with the reason on hover)."""
        self._general_reason = "" if available else reason
        for row in self.rows:
            self._apply_general(row)

    def _apply_general(self, row: ConceptRow) -> None:
        row.general.setEnabled(not self._general_reason)
        row.general.setToolTip(GENERAL_TIP + (f"\n\nUnavailable: {self._general_reason}" if self._general_reason else ""))
        if self._general_reason:
            row.general.setChecked(False)
