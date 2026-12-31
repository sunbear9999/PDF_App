"""The window that greets a new user: where to begin, without needing any AI."""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QDateTime, QLocale, QSettings, Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QMenu, QMessageBox, QPushButton, QScrollArea, QVBoxLayout,
    QWidget,
)

from core.events.domains.help_events import HelpIntent, HelpPayload
from core.help.walkthrough_loader import EXAMPLE_ID, RESEARCH_ID
from core.services.example_project.working_copy import last_used
from core.version import RELEASE_STAGE
from gui.base.core import UnifiedThemedMixin
from gui.components.capability_gate import open_ai_setup
from gui.components.flow_layout import FlowLayout
from gui.icons import with_icon

STARTUP_KEY, OLD_KEY = "show_welcome_on_startup", "show_help_on_startup"
KEY = "welcome_center"
LIMITS = "core.limits"
MOST_COPIES = 20


def shows_at_startup() -> bool:
    settings = QSettings("PDFMultitool", "Workspace")
    return settings.value(STARTUP_KEY, settings.value(OLD_KEY, True, type=bool), type=bool)


def set_shows_at_startup(on: bool) -> None:
    QSettings("PDFMultitool", "Workspace").setValue(STARTUP_KEY, bool(on))


def open_welcome(app_context, parent: Optional[QWidget]) -> Optional["WelcomeCenter"]:
    manager = getattr(app_context, "dialog_manager", None)
    if manager is None:
        return None
    return manager.show(WelcomeCenter, key=KEY, singleton=True, factory=lambda: WelcomeCenter(app_context, parent))


class WelcomeCenter(QDialog, UnifiedThemedMixin):
    """Never blocks Papyrus: closing it, or ignoring it, is always possible."""

    def __init__(self, app_context, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._ctx = app_context
        self._example = getattr(app_context, "example_project_service", None)
        self.setWindowTitle("Welcome to Papyrus")
        self.setMinimumSize(420, 320)
        self.resize(760, 640)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)
        self._build_greeting(root)
        self._build_choices(root)
        self._build_footer(root)
        self._refresh()
        if self._example is not None:
            self._example.changed.connect(self._refresh)
        manager = getattr(app_context, "theme_manager", None)
        self.apply_theme(manager.get_theme() if manager is not None else {})
        app_context.bus.theme_changed.connect(self._theme_changed)

    # ------------------------------------------------------------- layout

    def _build_greeting(self, root: QVBoxLayout) -> None:
        title = QLabel("Welcome to Papyrus", self)
        title.setObjectName("WelcomeTitle")
        about = QLabel("Collect sources, read and annotate them, connect evidence into arguments, and write. "
                       "<b>All of that works without installing any AI.</b>", self)
        about.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(about)

    def _build_choices(self, root: QVBoxLayout) -> None:
        area = QScrollArea(self)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget(area)
        page.setObjectName("WelcomePage")
        cards = QVBoxLayout(page)
        cards.setContentsMargins(0, 0, 4, 0)
        cards.setSpacing(8)
        self._build_example(cards, page)
        self._build_research(cards, page)
        _box, row = self._card(cards, page, "ai", "AI and model setup",
                               "Optional. Add search by meaning, text from scans, better name recognition or a chat model, one "
                               "at a time. Nothing is downloaded until you choose it.")
        self.ai_setup = self._button(row, "Choose what to add", "settings", lambda: open_ai_setup(self._ctx, parent=self.window()))
        _box, row = self._card(cards, page, "help", "Help",
                               f"Short answers and instructions, all offline. This is a {RELEASE_STAGE}: some features are "
                               "switched off until they are reliable.")
        self.help = self._button(row, "Help and documentation", "book", lambda: self._ask(HelpIntent.SHOW_CENTER))
        self.limits = self._button(row, "What is not in this version", "info",
                                   lambda: self._ask(HelpIntent.SHOW_TOPIC, topic_id=LIMITS))
        cards.addStretch(1)
        area.setWidget(page)
        root.addWidget(area, 1)

    def _build_example(self, cards: QVBoxLayout, page: QWidget) -> None:
        self.example_text, row = self._card(cards, page, "folder_open", "Look around in an example project", "")
        self.explore = self._button(row, "Explore the example project", "eye", self._explore)
        self.tutorial = self._button(row, "Start its guided tutorial", "graduation", self._start_tutorial)
        self.fresh = self._button(row, "Make another copy", "copy", lambda: self._leave(self._example.open_new))
        self.others = self._button(row, "Go to another copy", "folder_open", self._choose_copy)
        self.start_over = self._button(row, "Start over…", "reset", self._start_over)

    def _build_research(self, cards: QVBoxLayout, page: QWidget) -> None:
        _box, row = self._card(cards, page, "compass", "Do your own research, step by step",
                               "The full walkthrough begins with your own question and goes on to finding sources, reading, "
                               "mapping an argument and writing. It takes several sessions and keeps your place.")
        self.research = self._button(row, "Start the full research walkthrough", "play", lambda: self._leave(
            lambda: self._ask(HelpIntent.SHOW_WALKTHROUGH, tutorial_id=RESEARCH_ID)))
        self.browse = self._button(row, "Browse all guided walkthroughs", "graduation", lambda: self._leave(
            lambda: self._ask(HelpIntent.SHOW_WALKTHROUGH, data={"list": True})))

    def _card(self, cards: QVBoxLayout, page: QWidget, icon: str, title: str, text: str) -> tuple[QLabel, FlowLayout]:
        box = QFrame(page)
        box.setObjectName("WelcomeCard")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        layout.addWidget(with_icon(QLabel(f"<b>{title}</b>", box), icon))
        about = QLabel(text, box)
        about.setWordWrap(True)
        layout.addWidget(about)
        row = FlowLayout(spacing=6)
        layout.addLayout(row)
        cards.addWidget(box)
        return about, row

    @staticmethod
    def _button(row: FlowLayout, text: str, icon: str, action: Callable[[], None]) -> QPushButton:
        button = with_icon(QPushButton(text), icon)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: action())
        row.addWidget(button)
        return button

    def _build_footer(self, root: QVBoxLayout) -> None:
        row = QHBoxLayout()
        self.at_startup = QCheckBox("Show this when Papyrus starts", self)
        self.at_startup.setChecked(shows_at_startup())
        self.at_startup.setToolTip("You can always open it from the Help menu, or switch it on again in Settings → General.")
        self.at_startup.toggled.connect(set_shows_at_startup)
        self.go_on = with_icon(QPushButton("Continue to workspace", self), "send")
        self.go_on.setObjectName("WelcomeContinue")
        self.go_on.setDefault(True)
        self.go_on.clicked.connect(self.accept)
        row.addWidget(self.at_startup, 1)
        row.addWidget(self.go_on)
        root.addLayout(row)

    # ------------------------------------------------------------- state

    def _refresh(self) -> None:
        """What can be done with the example now."""
        service = self._example
        available = service is not None and service.available
        copied = available and (service.is_open() or service.last_copy() is not None)
        registry = getattr(getattr(self._ctx, "help_service", None), "walkthroughs", None)
        tutorial = available and registry is not None and registry.get(EXAMPLE_ID) is not None
        for button, shown in ((self.explore, available), (self.tutorial, tutorial), (self.fresh, copied),
                              (self.others, available and len(service.copies()) > 1), (self.start_over, copied)):
            button.setVisible(shown)
            button.setEnabled(available and not service.busy)
        self.explore.setText("Continue in the example project" if copied else "Explore the example project")
        if not available:
            self.example_text.setText("The example project is not included in this version.")
        elif service.busy:
            self.example_text.setText("Preparing your copy…")
        else:
            self.example_text.setText(f"{service.bundle.summary}<br>This project is already under way, with sources, notes and "
                                      "a partly finished map. You get a copy of your own to try things in.")

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.at_startup.setChecked(shows_at_startup())      # it may have changed in Settings
        self._refresh()

    # ------------------------------------------------------------- choices

    def _ask(self, intent: HelpIntent, **payload) -> None:
        self._ctx.bus.help_action_requested.emit(intent, HelpPayload(**payload))

    def _leave(self, action: Callable[[], None]) -> None:
        """For choices that go on in the main window."""
        self.accept()
        action()

    def _explore(self) -> None:
        self._leave(self._example.open)

    def _start_tutorial(self) -> None:
        self._leave(lambda: self._example.open(lambda: self._ask(HelpIntent.START_TUTORIAL, tutorial_id=EXAMPLE_ID)))

    def _choose_copy(self) -> None:
        """Every copy keeps its own changes and its own place in the tutorial."""
        menu, opened = QMenu(self), self._example.open_copy()
        for path in self._example.copies()[:MOST_COPIES]:
            when = QLocale().toString(QDateTime.fromSecsSinceEpoch(int(last_used(path))), QLocale.FormatType.ShortFormat)
            action = menu.addAction(f"{path.parent.name.replace('&', '&&')}, last used {when}")
            action.setEnabled(path != opened)
            action.triggered.connect(lambda _checked=False, chosen=path: self._leave(lambda: self._example.open_this(chosen)))
        menu.popup(self.others.mapToGlobal(self.others.rect().bottomLeft()))
        self.copies_menu = menu

    def _start_over(self) -> None:
        answer = QMessageBox.question(
            self, "Start over with the example",
            "Papyrus opens a fresh copy of the example project. Your current copy, with everything you changed in it, is "
            "kept under another name; Papyrus tells you where.",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Ok:
            self._leave(self._example.reset)

    # ------------------------------------------------------------- looks

    def _theme_changed(self, _name, theme) -> None:
        if isinstance(theme, dict):
            self.apply_theme(theme)

    def apply_theme(self, theme: dict) -> None:
        self._theme = theme
        panel, text, border, accent = (self._t(key) for key in ("bg_panel", "text_main", "border", "accent"))
        self.setStyleSheet(f"""
            QDialog, QWidget#WelcomePage, QScrollArea {{ background-color: {self._t("bg_main")}; color: {text}; }}
            QLabel, QCheckBox {{ color: {text}; background: transparent; }}
            QLabel#WelcomeTitle {{ font-size: 20px; font-weight: bold; }}
            QFrame#WelcomeCard {{ background-color: {panel}; border: 1px solid {border}; border-radius: 6px; }}
            QPushButton {{ background-color: {self._t("bg_main")}; color: {text}; border: 1px solid {border};
                           border-radius: 4px; padding: 6px 12px; }}
            QPushButton:hover, QPushButton:focus {{ border-color: {accent}; }}
            QPushButton#WelcomeContinue {{ background-color: {accent}; color: #ffffff; border: none; font-weight: bold; }}
            QPushButton#WelcomeContinue:hover {{ background-color: {self._t("accent_hover")}; }}
        """)


def nothing_else_is_asking() -> bool:
    """False while a question or a recovery message waits for an answer."""
    return QApplication.activeModalWidget() is None and QApplication.activePopupWidget() is None
