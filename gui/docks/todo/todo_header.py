"""Top of the To-do dock: list picker, view switch, filters, ⋯ menu, inline name prompt.

The inline prompt replaces modal name dialogs (new list, rename, new group, split into
steps): it opens in the dock, Enter accepts, Escape cancels.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu,
    QPlainTextEdit, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from gui.components.flow_layout import FlowLayout
from gui.components.todo_quick_add import STATUS_LABELS
from gui.icons import add_item, with_icon

VIEWS = (("outline", "outline", "Outline"), ("now", "play", "Now"), ("source", "document", "This source"))
STATUS_FILTERS = (("all", "", "All"), ("open", "", "Open"),
                  *((key, name, label) for key, (name, label) in STATUS_LABELS.items()))


class InlinePrompt(QFrame):
    """A one-line (or multi-line) question that opens inside the dock."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        self.label = QLabel(self)
        self.line, self.text = QLineEdit(self), QPlainTextEdit(self)
        self.text.setFixedHeight(90)
        row = QHBoxLayout()
        self.ok, cancel = QPushButton("OK", self), QPushButton("Cancel", self)
        row.addStretch(1)
        row.addWidget(self.ok)
        row.addWidget(cancel)
        for widget in (self.label, self.line, self.text):
            layout.addWidget(widget)
        layout.addLayout(row)
        self.ok.clicked.connect(self._accept)
        cancel.clicked.connect(self.close_prompt)
        self.line.returnPressed.connect(self._accept)
        self._callback: Optional[Callable[[str], None]] = None
        self.hide()

    def ask(self, question: str, callback: Callable[[str], None], *, text: str = "", multiline: bool = False,
            ok: str = "OK") -> None:
        self._callback = callback
        self.label.setText(question)
        self.ok.setText(ok)
        self.line.setVisible(not multiline)
        self.text.setVisible(multiline)
        editor = self.text if multiline else self.line
        if multiline:
            self.text.setPlainText(text)
        else:
            self.line.setText(text)
            self.line.selectAll()
        self.show()
        editor.setFocus()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close_prompt()
            return
        super().keyPressEvent(event)

    def _accept(self) -> None:
        value = self.text.toPlainText() if self.text.isVisible() else self.line.text()
        callback, self._callback = self._callback, None
        self.hide()
        if callback is not None and value.strip():
            callback(value)

    def close_prompt(self) -> None:
        self._callback = None
        self.hide()


class PlanPrompt(QFrame):
    """Shown while a list is empty: start from a research plan instead of a blank page."""

    def __init__(self, on_start: Callable[[], None], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        label = QLabel("This list is empty. Type a to-do above, add things with the To-do buttons across the app, "
                       "or start from a research plan: the Research Walkthrough broken into steps, or one of "
                       "your own templates.", self)
        label.setWordWrap(True)
        self.button = with_icon(QPushButton("Start a research plan…", self), "mapping")
        self.button.clicked.connect(lambda _=False: on_start())
        layout.addWidget(label)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignLeft)
        self.hide()


class TodoHeader(QWidget):
    list_chosen = Signal(str)
    view_chosen = Signal(str)
    filters_changed = Signal()
    unfocus_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        top = FlowLayout()
        self.list_combo = QComboBox(self)
        self.list_combo.setMinimumContentsLength(12)
        self.list_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.list_combo.activated.connect(lambda _i: self.list_chosen.emit(self.list_combo.currentData() or ""))
        top.addWidget(self.list_combo)
        self.view_buttons = QButtonGroup(self)
        self.view_buttons.setExclusive(True)
        self.view_widgets: Dict[str, QPushButton] = {}
        for key, name, label in VIEWS:
            button = with_icon(QPushButton(label, self), name)
            button.setCheckable(True)
            button.setChecked(key == "outline")
            button.clicked.connect(lambda _c=False, k=key: self.view_chosen.emit(k))
            self.view_buttons.addButton(button)
            self.view_widgets[key] = button
            top.addWidget(button)
        self.menu_button = QToolButton(self)
        with_icon(self.menu_button, "more", "")
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self.menu_button)
        self.menu_button.setMenu(self.menu)
        top.addWidget(self.menu_button)
        layout.addLayout(top)
        layout.addLayout(self._filters())
        self.crumb = QFrame(self)
        crumb_row = QHBoxLayout(self.crumb)
        crumb_row.setContentsMargins(0, 0, 0, 0)
        self.crumb_back = with_icon(QPushButton("Whole list", self.crumb), "previous")
        self.crumb_back.clicked.connect(self.unfocus_requested.emit)
        self.crumb_label = QLabel(self.crumb)
        self.crumb_label.setTextFormat(Qt.TextFormat.PlainText)
        crumb_row.addWidget(self.crumb_back)
        crumb_row.addWidget(self.crumb_label, 1)
        self.crumb.hide()
        layout.addWidget(self.crumb)
        self.prompt = InlinePrompt(self)
        layout.addWidget(self.prompt)

    def _filters(self) -> FlowLayout:
        row = FlowLayout()
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Search to-dos…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.filters_changed.emit())
        self.status = QComboBox(self)
        for key, name, label in STATUS_FILTERS:
            add_item(self.status, name, label, key)
        self.status.currentIndexChanged.connect(lambda _i: self.filters_changed.emit())
        self.tag = QComboBox(self)
        self.tag.addItem("Any tag", "")
        self.tag.currentIndexChanged.connect(lambda _i: self.filters_changed.emit())
        self.due_only = QCheckBox("Has due date", self)
        self.due_only.toggled.connect(lambda _b: self.filters_changed.emit())
        for widget in (self.search, self.status, self.tag, self.due_only):
            row.addWidget(widget)
        return row

    # -------------------------------------------------------------------- data
    def set_lists(self, lists: List[Dict[str, Any]], active: str) -> None:
        self.list_combo.blockSignals(True)
        self.list_combo.clear()
        for row in lists:
            count = row.get("open_count", 0)
            self.list_combo.addItem(f"{row['title']} ({count})" if count else row["title"], row["list_id"])
        index = self.list_combo.findData(active)
        self.list_combo.setCurrentIndex(max(0, index))
        self.list_combo.blockSignals(False)

    def set_tags(self, tags: List[str]) -> None:
        current = self.tag.currentData()
        self.tag.blockSignals(True)
        self.tag.clear()
        self.tag.addItem("Any tag", "")
        for tag in sorted(set(tags)):
            self.tag.addItem(f"#{tag}", tag)
        self.tag.setCurrentIndex(max(0, self.tag.findData(current)))
        self.tag.blockSignals(False)

    def filters(self) -> Dict[str, Any]:
        return {"text": self.search.text(), "status": self.status.currentData(), "tag": self.tag.currentData(),
                "due": self.due_only.isChecked()}

    def set_view(self, view: str) -> None:
        button = self.view_widgets.get(view)
        if button is not None:
            button.setChecked(True)
        self.list_combo.setEnabled(view != "source")

    def show_focus(self, title: str) -> None:
        self.crumb_label.setText(f"Focused on: {title}" if title else "")
        self.crumb.setVisible(bool(title))
