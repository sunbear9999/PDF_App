"""One thing that can be installed: what it is for, what it costs, how it is doing."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from core.models.capability_models import SetupFacts
from core.services.system import setup_items
from core.services.system.install_manager import InstallJob, InstallState
from core.services.system.setup_items import SetupItem, size_text
from gui.components.flow_layout import FlowLayout
from gui.components.settings_styles import btn_default, btn_primary, btn_small_remove, label_style, progress_bar_style, theme_value
from gui.icons import with_icon
from gui.theme.live_style import hold_theme, themed_style

NOT_REMOVABLE = frozenset({"dependency:tesseract_ocr"})     # installed by the system, removed there too


class SetupItemCard(QFrame):
    install_requested = Signal(object)          # SetupItem
    cancel_requested = Signal(object)
    remove_requested = Signal(object)
    switch_on_requested = Signal(object)
    help_requested = Signal(str)

    def __init__(self, item: SetupItem, theme: dict, parent=None) -> None:
        super().__init__(parent)
        self.item, self._theme = item, theme
        hold_theme(self, "_theme")
        self.setObjectName("setupItem")
        self._frame("border")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)
        top = QHBoxLayout()
        name = QLabel(item.name)
        themed_style(name, lambda t: label_style(t, size=13) + " font-weight: 700;", theme)
        name.setWordWrap(True)
        self.state = QLabel()
        themed_style(self.state, lambda t: label_style(t, muted=True, size=12), theme)
        self.state.setWordWrap(True)
        self.state.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(name, 1)
        top.addWidget(self.state, 1)
        layout.addLayout(top)
        layout.addWidget(self._line(item.enables, muted=False))
        size = size_text(item.download_bytes)
        cost = [f"Download: {size}." if size else "", item.needs, setup_items.OFFLINE + "."]
        layout.addWidget(self._line(" ".join(filter(None, cost))))
        if item.note:
            layout.addWidget(self._line(item.note))
        self.message = self._line("")
        layout.addWidget(self.message)
        self.bar = QProgressBar()
        self.bar.setFixedHeight(10)
        self.bar.setTextVisible(False)
        themed_style(self.bar, progress_bar_style, theme)
        layout.addWidget(self.bar)
        layout.addLayout(self._buttons(size))

    def _line(self, text: str, muted: bool = True) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        themed_style(label, lambda t: label_style(t, muted=muted, size=12), self._theme)
        return label

    def _buttons(self, size: str) -> FlowLayout:
        row = FlowLayout(spacing=6)
        self.install = QPushButton()
        self._install_text = f"Install ({size})" if size else "Install"
        self.cancel, self.remove = with_icon(QPushButton("Cancel"), "close"), QPushButton("Remove")
        self.switch_on, self.help = QPushButton("Use in this project"), with_icon(QPushButton("Learn more"), "help")
        for button, style, signal in (
                (self.install, btn_primary, self.install_requested), (self.switch_on, btn_primary, self.switch_on_requested),
                (self.cancel, btn_default, self.cancel_requested), (self.remove, btn_small_remove, self.remove_requested)):
            themed_style(button, style, self._theme)
            button.clicked.connect(lambda _=False, s=signal: s.emit(self.item))
            button.setAccessibleName(f"{button.text() or 'Install'}: {self.item.name}")
            row.addWidget(button)
        themed_style(self.help, btn_default, self._theme)
        self.help.clicked.connect(lambda: self.help_requested.emit(self.item.help_topic))
        row.addWidget(self.help)
        return row

    def show_state(self, facts: SetupFacts, job: Optional[InstallJob]) -> None:
        there = setup_items.installed(self.item, facts)
        busy = job is not None and job.active
        failed = job is not None and job.state is InstallState.FAILED and not there
        offer = not busy and setup_items.can_switch_on(self.item, facts)
        self.state.setText(self._state_text(facts, there, busy, failed))
        self.message.setText(self._message(there, job, busy, failed, offer))
        self.message.setVisible(bool(self.message.text()))
        self.bar.setVisible(busy)
        if busy:
            self.bar.setRange(0, 100 if job.percent >= 0 else 0)
            self.bar.setValue(max(0, job.percent))
        self.install.setVisible(facts.known and not there and not busy)
        self.install.setText("Try again" if failed else "Repair" if setup_items.damaged(self.item, facts)
                             else self._install_text)
        self.cancel.setVisible(busy)
        self.cancel.setEnabled(busy and job.state is not InstallState.CANCELLING)
        self.switch_on.setVisible(offer)
        self.remove.setVisible(there == "Installed" and not busy and self.item.kind in {"model", "dependency", "voice"}
                               and self.item.target not in NOT_REMOVABLE)

    def _state_text(self, facts: SetupFacts, there: str, busy: bool, failed: bool) -> str:
        if not facts.known:
            return "Checking…"
        if busy:
            return "Installing"
        if failed:
            return "Not installed: something went wrong"
        if there:
            return there
        return "Damaged: repair it" if setup_items.damaged(self.item, facts) else "Not installed"

    def _message(self, there: str, job, busy: bool, failed: bool, offer: bool) -> str:
        if busy or failed:
            return job.message
        if offer:
            return (f"{self.item.after_install} It is switched off until you choose to use it. Sources you already "
                    "processed keep their results; run “Rerun stale” on them to use it there.")
        return self.item.after_install if there and not self.item.setting_key else ""

    def highlight(self, on: bool = True) -> None:
        self._frame("accent" if on else "border")

    def _frame(self, color: str) -> None:
        themed_style(self, lambda t: (
            f"#setupItem {{ background: {theme_value(t, 'bg_panel', '#2b2b2b')}; border: "
                           f"{2 if color == 'accent' else 1}px solid {theme_value(t, color, '#444')}; "
                           "border-radius: 8px; }"), self._theme)
