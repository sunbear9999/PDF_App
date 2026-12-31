"""The widgets of one walkthrough step, laid out for a narrow dock. No behaviour lives here."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from gui.components.action_tooltips import tooltip
from gui.components.capability_gate import CapabilityNotice
from gui.components.flow_layout import FlowLayout
from gui.help.help_images import LINKS_ONLY, HelpText
from gui.help.walkthrough_cards import CalloutCard, CollapsibleCard, HooksBar, TickRow
from gui.icons import with_icon


def _text(parent: QWidget, markdown: bool = False) -> QLabel:
    label = QLabel("", parent)
    label.setWordWrap(True)
    if markdown:
        label.setTextFormat(Qt.TextFormat.MarkdownText)
        label.setTextInteractionFlags(LINKS_ONLY)
    return label


class PlayerView(QWidget):
    def __init__(self, app_context, spec, parent: QWidget) -> None:
        super().__init__(parent)
        self._ctx, self._spec = app_context, spec
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)
        self._build_header(root)
        self._build_page(root)
        self._build_footer(root)

    def _build_header(self, root: QVBoxLayout) -> None:
        row = QHBoxLayout()
        self.list_button = with_icon(QPushButton("All walkthroughs", self), "previous")
        self.list_button.setToolTip("Back to the list. Your place here is kept.")
        self.counter = QLabel("", self)
        self.counter.setObjectName("WalkthroughCounter")
        row.addWidget(self.list_button)
        row.addStretch(1)
        row.addWidget(self.counter)
        root.addLayout(row)
        title = _text(self)
        title.setText(f"<b>{self._spec.title}</b>")
        root.addWidget(title)
        if self._spec.subtitle:
            subtitle = _text(self)
            subtitle.setText(self._spec.subtitle)
            root.addWidget(subtitle)
        self.progress = QProgressBar(self)
        self.progress.setMaximumHeight(8)
        self.progress.setTextVisible(False)
        self.progress.setMaximum(max(1, len(self._spec.steps)))
        self.progress.setAccessibleName("Steps done")
        root.addWidget(self.progress)
        jump_row = QHBoxLayout()
        self.jump = QComboBox(self)
        self.jump.setToolTip(self._spec.label("jump_tooltip", "Jump to any step"))
        self.jump.setAccessibleName("Step")
        self.jump.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for step in self._spec.steps:
            self.jump.addItem(step.short_title, step.id)
        self.ai_badge = _text(self)
        self.ai_badge.setText(self._spec.label("ai_off_badge", "AI is off — manual mode"))
        self.ai_badge.hide()
        jump_row.addWidget(self.jump, 1)
        jump_row.addWidget(self.ai_badge)
        root.addLayout(jump_row)

    def _build_page(self, root: QVBoxLayout) -> None:
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget(self.scroll)
        body = QVBoxLayout(page)
        body.setContentsMargins(0, 2, 4, 2)
        body.setSpacing(8)
        spec = self._spec
        self.intro_cards = [
            CollapsibleCard(title, text, expanded=expanded, parent=page)
            for title, text, expanded in ((spec.disclaimer_title, spec.disclaimer, True),
                                          (spec.example_topic_label, spec.example_topic, False)) if text]
        for card in self.intro_cards:
            body.addWidget(card)
        self.needs = CapabilityNotice(self._ctx, page)             # what the whole walkthrough needs
        self.context_box = CalloutCard(page)
        self.step_title, self.step_body = _text(page), HelpText(page)
        self.step_needs = _text(page)                               # "No models needed · Internet needed"
        self.step_needs.setObjectName("WalkthroughNeeds")
        self.habit_box, self.ai_off_box = CalloutCard(page), CalloutCard(page)
        self.contradiction_box, self.loop_box = CalloutCard(page), CalloutCard(page)
        self.missing = CapabilityNotice(self._ctx, page)            # high up: its button must not lie below the edge
        for widget in (self.needs, self.context_box, self.step_title, self.step_needs, self.missing, self.habit_box, self.step_body, self.ai_off_box):
            body.addWidget(widget)
        self._build_other_way(page, body)
        body.addWidget(self.contradiction_box)
        body.addWidget(self.loop_box)
        self.check_header = _text(page)
        self.check_box = QWidget(page)
        self.check_layout = QVBoxLayout(self.check_box)
        self.check_layout.setContentsMargins(0, 0, 0, 0)
        self.check_layout.setSpacing(4)
        self.hooks_bar = HooksBar(page)
        self.show_object = with_icon(QPushButton("", page), "select_target")
        self.tip = _text(page, markdown=True)
        self.hints = _text(page, markdown=True)
        self.hint_button = with_icon(QPushButton("", page), "idea")
        self.hint_button.setToolTip("Hints open one at a time. None of them says what to conclude.")
        self.help_button = with_icon(QPushButton("Read more in Help", page), "help")
        self.completed_box = CalloutCard(page)
        for widget in (self.check_header, self.check_box, self.hooks_bar, self.tip):
            body.addWidget(widget)
        body.insertWidget(body.indexOf(self.hooks_bar), self.show_object, 0, Qt.AlignmentFlag.AlignLeft)
        body.insertWidget(body.indexOf(self.tip), self.hints)
        body.insertWidget(body.indexOf(self.tip), self.hint_button, 0, Qt.AlignmentFlag.AlignLeft)
        body.addWidget(self.help_button, 0, Qt.AlignmentFlag.AlignLeft)
        body.addWidget(self.completed_box)
        body.addStretch(1)
        self.scroll.setWidget(page)
        root.addWidget(self.scroll, 1)

    def _build_other_way(self, page: QWidget, body: QVBoxLayout) -> None:
        """Shown when the step needs something that is not installed."""
        self.missing_text = _text(page, markdown=True)
        self.other_way = QPushButton("", page)
        body.addWidget(self.missing_text)
        body.addWidget(self.other_way, 0, Qt.AlignmentFlag.AlignLeft)

    def _build_footer(self, root: QVBoxLayout) -> None:
        self.status = _text(self)
        self.status.hide()
        self.done_mark = with_icon(QLabel("Step done", self), "check")
        self.done_mark.hide()
        root.addWidget(self.status)
        root.addWidget(self.done_mark)
        row = FlowLayout()
        self.show_where = QPushButton(self._spec.label("show_where", "Show me where"), self)
        self.show_where.setToolTip(tooltip(self._ctx, "app.walkthrough_show_where", "Highlight control"))
        self.prev = QPushButton(self._spec.label("prev", "← Back"), self)
        self.prev.setToolTip(tooltip(self._ctx, "app.walkthrough_prev", "Previous step"))
        self.next = QPushButton(self._spec.label("next", "Next →"), self)
        self.next.setToolTip(tooltip(self._ctx, "app.walkthrough_next", "Next step"))
        self.skip = QPushButton(self._spec.label("skip", "Skip this step"), self)
        self.reset = QPushButton(self._spec.label("reset", "Reset"), self)
        self.reset.setToolTip("Clear your progress in this walkthrough. Your research is not touched.")
        self.go_on = with_icon(QPushButton("Next walkthrough", self), "play")       # on the last step only
        for button in (self.show_where, self.prev, self.next, self.go_on, self.skip, self.reset):
            row.addWidget(button)
        root.addLayout(row)

    def fill_checklist(self, items, is_checked, on_toggled) -> list[QCheckBox]:
        while self.check_layout.count():
            widget = self.check_layout.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        self.check_header.setVisible(bool(items))
        self.check_box.setVisible(bool(items))
        boxes = []
        for item in items:
            row = TickRow(item.label, self.check_box)
            row.box.setChecked(is_checked(item.id))
            row.box.toggled.connect(lambda checked, key=item.id: on_toggled(key, checked))
            self.check_layout.addWidget(row)
            boxes.append(row.box)
        return boxes
