"""
gui/help/help_center_dialog.py

Searchable Help Center — replaces the old HelpDialog.

Opens via:
    app_context.dialog_manager.show(
        HelpCenterDialog, key="help_center", singleton=True,
        factory=lambda: HelpCenterDialog(app_context, parent=main_window),
    )

Accepts AppContext, never MainWindow directly.
"""
from __future__ import annotations

import logging
from typing import Optional, TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QSplitter, QTabWidget, QTextBrowser,
    QVBoxLayout, QWidget, QFrame,
)

from gui.base.core import UnifiedThemedMixin

if TYPE_CHECKING:
    from gui.app_context import AppContext
    from core.help.models import HelpTopic

log = logging.getLogger(__name__)


class HelpCenterDialog(QDialog, UnifiedThemedMixin):
    """
    Searchable help center with category navigation and full topic view.

    Content is loaded dynamically from HelpRegistry; no hardcoded topic text lives here.
    """

    def __init__(self, app_context: "AppContext", parent=None) -> None:
        super().__init__(parent)
        self._ctx = app_context
        self._current_topic: Optional["HelpTopic"] = None
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self._run_search)

        self.setWindowTitle("Papyrus Help Center")
        self.setMinimumSize(700, 500)
        self.resize(920, 640)

        self._build_ui()
        self._load_categories()
        self._apply_current_theme()

        # Live theme updates
        app_context.bus.theme_changed.connect(self._on_theme_changed)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        root.addWidget(self._build_walkthrough_banner())

        self._tabs = QTabWidget(self)
        self._tabs.addTab(self._build_topics_tab(), "Help Topics")
        self._tabs.addTab(self._build_tutorials_tab(), "Interactive Tutorials")
        root.addWidget(self._tabs, stretch=1)

        # Bottom bar
        bar = QHBoxLayout()
        bar.addStretch()
        close_btn = QPushButton("Close")
        close_btn.setObjectName("HelpCloseBtn")
        close_btn.clicked.connect(self.accept)
        bar.addWidget(close_btn)
        root.addLayout(bar)

    def _build_walkthrough_banner(self) -> QFrame:
        banner = QFrame(self)
        banner.setObjectName("HelpWalkthroughBanner")
        lay = QHBoxLayout(banner)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(10)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        title = QLabel("<b>🧭 Recommended: Guided Research Walkthrough</b>", banner)
        desc = QLabel(
            "Step through a real research workflow—from framing a question and checking "
            "contradictions to drafting with verified page pinpoints.",
            banner,
        )
        desc.setWordWrap(True)
        text_col.addWidget(title)
        text_col.addWidget(desc)
        lay.addLayout(text_col, 1)

        self._walkthrough_btn = QPushButton(self._walkthrough_button_label(), banner)
        self._walkthrough_btn.setObjectName("HelpWalkthroughBtn")
        self._walkthrough_btn.clicked.connect(self._on_open_walkthrough)
        lay.addWidget(self._walkthrough_btn)
        return banner

    def _walkthrough_button_label(self) -> str:
        hs = getattr(self._ctx, "help_service", None)
        spec = getattr(hs, "walkthrough_spec", None)
        store = getattr(hs, "progress_store", None)
        if spec is None or store is None:
            return "Open Walkthrough"
        state = store.load_walkthrough_state(spec.id)
        idx = state.get("step_index", 0)
        if state.get("completed"):
            return "Review Walkthrough"
        if idx > 0 or state.get("checked_ids"):
            return f"Resume (Step {idx + 1} of {len(spec.steps)})"
        return "Start Walkthrough"

    def _build_topics_tab(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 8, 6, 6)
        layout.setSpacing(8)

        self._search_bar = QLineEdit()
        self._search_bar.setPlaceholderText("Search help topics…")
        self._search_bar.textChanged.connect(self._on_search_changed)
        self._search_bar.setClearButtonEnabled(True)
        layout.addWidget(self._search_bar)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(4)
        self._list_label = QLabel("Categories")
        self._list_label.setObjectName("HelpListLabel")
        left_layout.addWidget(self._list_label)
        self._topic_list = QListWidget()
        self._topic_list.setObjectName("HelpTopicList")
        self._topic_list.currentItemChanged.connect(self._on_list_selection_changed)
        left_layout.addWidget(self._topic_list, stretch=1)
        splitter.addWidget(left)

        right = QFrame()
        right.setObjectName("HelpRightPanel")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 0, 0, 0)
        right_layout.setSpacing(6)
        self._topic_title = QLabel()
        self._topic_title.setObjectName("HelpTopicTitle")
        self._topic_title.setWordWrap(True)
        right_layout.addWidget(self._topic_title)
        self._topic_body = QTextBrowser()
        self._topic_body.setObjectName("HelpTopicBody")
        self._topic_body.setOpenExternalLinks(False)
        right_layout.addWidget(self._topic_body, stretch=1)
        self._tutorial_btn = QPushButton("▶  Start Related Tutorial")
        self._tutorial_btn.setObjectName("HelpTutorialBtn")
        self._tutorial_btn.hide()
        self._tutorial_btn.clicked.connect(self._on_start_tutorial)
        right_layout.addWidget(self._tutorial_btn)
        splitter.addWidget(right)

        splitter.setSizes([220, 700])
        layout.addWidget(splitter, stretch=1)
        return page

    def _build_tutorials_tab(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 8, 6, 6)
        layout.setSpacing(8)

        intro = QLabel(
            "Short spotlight tutorials for individual features. Pick one to launch interactive hints.",
            page,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self._tutorials_list = QListWidget(page)
        self._tutorials_list.setObjectName("HelpTutorialsList")
        self._tutorials_list.itemDoubleClicked.connect(lambda _item: self._on_launch_selected_tutorial())
        layout.addWidget(self._tutorials_list, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self._launch_tut_btn = QPushButton("▶  Start Selected Tutorial", page)
        self._launch_tut_btn.setObjectName("HelpTutorialBtn")
        self._launch_tut_btn.clicked.connect(self._on_launch_selected_tutorial)
        btn_row.addWidget(self._launch_tut_btn)
        layout.addLayout(btn_row)

        self._populate_tutorials_list()
        return page

    def _populate_tutorials_list(self) -> None:
        self._tutorials_list.clear()
        hs = getattr(self._ctx, "help_service", None)
        reg = getattr(hs, "tutorial_registry", None)
        store = getattr(hs, "progress_store", None)
        if reg is None:
            return
        for tut in reg.all_tutorials():
            done = store.is_completed(tut.id) if store else False
            prefix = "✓ " if done else ""
            item = QListWidgetItem(f"{prefix}{tut.title}  ({tut.estimated_minutes} min — {tut.category})")
            item.setData(Qt.ItemDataRole.UserRole, tut.id)
            self._tutorials_list.addItem(item)
        if self._tutorials_list.count() > 0:
            self._tutorials_list.setCurrentRow(0)

    def _on_launch_selected_tutorial(self) -> None:
        item = self._tutorials_list.currentItem()
        if not item:
            return
        tid = item.data(Qt.ItemDataRole.UserRole)
        if tid:
            from core.events.domains.help_events import HelpIntent, HelpPayload
            self._ctx.bus.help_action_requested.emit(
                HelpIntent.START_TUTORIAL, HelpPayload(tutorial_id=tid)
            )
            self.accept()

    def _on_open_walkthrough(self) -> None:
        from core.events.domains.help_events import HelpIntent, HelpPayload
        self._ctx.bus.help_action_requested.emit(HelpIntent.SHOW_WALKTHROUGH, HelpPayload())
        self.accept()

    # ------------------------------------------------------------------
    # Data loading
    # ------------------------------------------------------------------

    def _get_registry(self):
        hs = getattr(self._ctx, "help_service", None)
        return hs.help_registry if hs else None

    def _load_categories(self) -> None:
        reg = self._get_registry()
        if not reg:
            return
        self._topic_list.clear()
        all_item = QListWidgetItem("All Topics")
        all_item.setData(Qt.ItemDataRole.UserRole, None)  # None = all categories
        self._topic_list.addItem(all_item)
        for cat in sorted(reg.get_categories()):
            item = QListWidgetItem(cat)
            item.setData(Qt.ItemDataRole.UserRole, cat)
            self._topic_list.addItem(item)
        self._list_label.setText("Categories")
        if self._topic_list.count() > 0:
            self._topic_list.setCurrentRow(0)

    def _populate_list_with_topics(self, topics: list) -> None:
        """Switch list to show individual topics (during search)."""
        self._topic_list.clear()
        self._list_label.setText(f"Results ({len(topics)})")
        for t in topics:
            item = QListWidgetItem(t.title)
            item.setData(Qt.ItemDataRole.UserRole, t)
            self._topic_list.addItem(item)
        if self._topic_list.count() > 0:
            self._topic_list.setCurrentRow(0)

    # ------------------------------------------------------------------
    # Interaction handlers
    # ------------------------------------------------------------------

    def _on_search_changed(self, text: str) -> None:
        self._search_timer.start()

    def _run_search(self) -> None:
        text = self._search_bar.text().strip()
        reg = self._get_registry()
        if not reg:
            return
        if not text:
            self._load_categories()
            return
        results = reg.search(text)
        self._populate_list_with_topics(results)

    def _on_list_selection_changed(self, current: Optional[QListWidgetItem], _prev) -> None:
        if not current:
            return
        data = current.data(Qt.ItemDataRole.UserRole)
        if data is None:
            # "All Topics" category row
            reg = self._get_registry()
            if reg:
                topics = reg.all_topics()
                if topics:
                    self._display_topic(topics[0])
        elif isinstance(data, str):
            # Category name
            reg = self._get_registry()
            if reg:
                topics = reg.get_by_category(data)
                if topics:
                    self._display_topic(topics[0])
        else:
            # HelpTopic object (from search results)
            self._display_topic(data)

    def _display_topic(self, topic: "HelpTopic") -> None:
        self._current_topic = topic
        self._topic_title.setText(f"<b>{topic.title}</b>")
        body_text = topic.body
        # Render markdown if QTextBrowser supports it (PySide6 ≥ 6.4)
        if hasattr(self._topic_body, "setMarkdown"):
            self._topic_body.setMarkdown(body_text)
        else:
            self._topic_body.setPlainText(body_text)
        if topic.tutorial_ids:
            self._tutorial_btn.setProperty("_tutorial_ids", topic.tutorial_ids)
            self._tutorial_btn.show()
        else:
            self._tutorial_btn.hide()

    def _on_start_tutorial(self) -> None:
        ids = self._tutorial_btn.property("_tutorial_ids") or []
        if ids:
            from core.events.domains.help_events import HelpIntent, HelpPayload
            self._ctx.bus.help_action_requested.emit(
                HelpIntent.START_TUTORIAL, HelpPayload(tutorial_id=ids[0])
            )
            self.accept()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def show_topic(self, topic_id: str) -> None:
        """Jump directly to a topic by ID. Called by HelpGUICoordinator for F1/What's This?."""
        self._tabs.setCurrentIndex(0)
        reg = self._get_registry()
        if not reg:
            return
        topic = reg.get(topic_id)
        if topic:
            self._display_topic(topic)

    def show_tutorials_tab(self) -> None:
        """Switch directly to the Interactive Tutorials list tab."""
        self._populate_tutorials_list()
        self._tabs.setCurrentIndex(1)

    # ------------------------------------------------------------------
    # Theming
    # ------------------------------------------------------------------

    def _on_theme_changed(self, _intent, theme) -> None:
        if isinstance(theme, dict):
            self.apply_theme(theme)

    def _apply_current_theme(self) -> None:
        tm = getattr(self._ctx, "theme_manager", None)
        if tm:
            self.apply_theme(tm.get_theme())

    def apply_theme(self, theme: dict) -> None:
        self._theme = theme
        bg = self._t("bg_main")
        bg_panel = self._t("bg_panel")
        text = self._t("text_main")
        text_muted = self._t("text_muted")
        accent = self._t("accent")
        border = self._t("border")
        self.setStyleSheet(f"""
            QDialog {{ background-color: {bg}; color: {text}; }}
            QLineEdit {{ background-color: {bg_panel}; color: {text}; border: 1px solid {border};
                         border-radius: 4px; padding: 6px; }}
            QListWidget {{ background-color: {bg_panel}; color: {text}; border: 1px solid {border}; }}
            QListWidget::item:selected {{ background-color: {accent}; color: #ffffff; }}
            QTextBrowser {{ background-color: {bg_panel}; color: {text}; border: 1px solid {border};
                            padding: 8px; }}
            QLabel#HelpTopicTitle {{ color: {text}; font-size: 15px; font-weight: bold;
                                     padding: 4px 0; }}
            QLabel#HelpListLabel {{ color: {text_muted}; font-size: 11px; font-weight: bold;
                                    padding: 2px 0; }}
            QPushButton {{ background-color: {bg_panel}; color: {text}; border: 1px solid {border};
                           border-radius: 4px; padding: 6px 14px; }}
            QPushButton:hover {{ border-color: {accent}; }}
            QPushButton#HelpTutorialBtn {{ background-color: {accent}; color: #ffffff;
                                           border: none; font-weight: bold; }}
            QPushButton#HelpTutorialBtn:hover {{ background-color: {self._t("accent_hover")}; }}
            QFrame#HelpWalkthroughBanner {{ background-color: {bg_panel};
                                            border: 1px solid {accent}; border-radius: 6px; }}
            QPushButton#HelpWalkthroughBtn {{ background-color: {accent}; color: #ffffff;
                                              border: none; font-weight: bold; padding: 7px 14px; }}
            QPushButton#HelpWalkthroughBtn:hover {{ background-color: {self._t("accent_hover")}; }}
        """)
