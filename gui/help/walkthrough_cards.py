"""
gui/help/walkthrough_cards.py

Small palette-styled card widgets reused by ResearchWalkthroughPanel.
All colours come from Qt ``palette()`` roles so themes update cleanly.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget


def tinted_box_css(
    widget: QWidget,
    role: QPalette.ColorRole = QPalette.ColorRole.Highlight,
) -> str:
    pal = widget.palette()
    base = pal.color(QPalette.ColorRole.AlternateBase)
    border = pal.color(role)
    border.setAlpha(150)
    text = pal.color(QPalette.ColorRole.Text)
    return (
        f"QFrame {{ background-color: {base.name()}; "
        f"border: 1px solid {border.name()}; border-radius: 6px; }}"
        f"QLabel {{ color: {text.name()}; background: transparent; border: none; }}"
    )


class CollapsibleCard(QFrame):
    """Lightweight palette-styled collapsible note card."""

    def __init__(self, title: str, body_md: str, expanded: bool = False, parent=None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(4)

        self._toggle = QToolButton(self)
        self._toggle.setCheckable(True)
        self._toggle.setChecked(expanded)
        self._toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self._toggle.setText(title)
        self._toggle.setAutoRaise(True)
        self._toggle.toggled.connect(self._on_toggled)
        lay.addWidget(self._toggle)

        self._body = QLabel(self)
        self._body.setWordWrap(True)
        self._body.setTextFormat(Qt.TextFormat.MarkdownText)
        self._body.setText(body_md)
        self._body.setVisible(expanded)
        lay.addWidget(self._body)
        self.refresh_style()

    def set_expanded(self, expanded: bool) -> None:
        self._toggle.setChecked(expanded)

    def _on_toggled(self, checked: bool) -> None:
        self._toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        self._body.setVisible(checked)

    def refresh_style(self, role: QPalette.ColorRole = QPalette.ColorRole.Mid) -> None:
        self.setStyleSheet(tinted_box_css(self, role))


class CalloutCard(QFrame):
    """Compact heading + markdown body callout tinted from the active palette."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(2)
        self._head = QLabel("", self)
        self._head.setWordWrap(True)
        self._body = QLabel("", self)
        self._body.setWordWrap(True)
        self._body.setTextFormat(Qt.TextFormat.MarkdownText)
        lay.addWidget(self._head)
        lay.addWidget(self._body)
        self.setVisible(False)
        self.setStyleSheet(tinted_box_css(self, QPalette.ColorRole.Highlight))

    def set_content(
        self,
        heading: str,
        text: str,
        role: QPalette.ColorRole = QPalette.ColorRole.Highlight,
    ) -> None:
        visible = bool(text.strip())
        self.setVisible(visible)
        if visible:
            self._head.setText(f"<b>{heading}</b>")
            self._body.setText(text)
            self.setStyleSheet(tinted_box_css(self, role))


class HooksBar(QFrame):
    """Optional interactive spotlight buttons shown inline inside a walkthrough step."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        from gui.components.flow_layout import FlowLayout
        from PySide6.QtWidgets import QPushButton

        self._btn_cls = QPushButton
        self._buttons: list[QPushButton] = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 6)
        outer.setSpacing(4)
        self._header = QLabel("", self)
        self._header.setWordWrap(True)
        outer.addWidget(self._header)
        self._flow = FlowLayout()
        outer.addLayout(self._flow)
        self.setVisible(False)

    def populate(self, heading: str, hooks: list, ai_on: bool, hint: str, ai_tip: str, on_click) -> None:
        self._buttons.clear()
        while self._flow.count():
            item = self._flow.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        if not hooks:
            self.setVisible(False)
            return
        self.setStyleSheet(tinted_box_css(self, QPalette.ColorRole.Mid))
        self._header.setText(f"<b>{heading}</b>")
        for hook in hooks:
            btn = self._btn_cls(hook.label, self)
            if hook.ai_only and not ai_on:
                btn.setEnabled(False)
                btn.setToolTip(ai_tip)
            else:
                btn.setToolTip(hint)
                btn.clicked.connect(lambda _c=False, h=hook: on_click(h))
            self._flow.addWidget(btn)
            self._buttons.append(btn)
        self.setVisible(True)

    @property
    def buttons(self) -> list:
        return list(self._buttons)


class TickRow(QWidget):
    """A tick box whose sentence wraps. A plain one would end in "…" in a narrow dock."""

    def __init__(self, text: str, parent: QWidget) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.box = QCheckBox(self)
        self.box.setAccessibleName(text)
        self.label = QLabel(text, self)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        row.addWidget(self.box, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.label, 1)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.box.toggle()
