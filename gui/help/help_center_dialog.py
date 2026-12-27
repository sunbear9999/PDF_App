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
from typing import List, Optional, TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget, QFrame,
)

from gui.base.core import UnifiedThemedMixin
from gui.help.help_page import HelpPage
from gui.icons import with_icon

if TYPE_CHECKING:
    from gui.app_context import AppContext
    from core.help.models import HelpTopic

log = logging.getLogger(__name__)


class HelpCenterDialog(QDialog, UnifiedThemedMixin):
    """
    Contents on the left (seven categories that open), one page on the right, search above.

    Content comes from HelpRegistry; no topic text lives here.
    """

    def __init__(self, app_context: "AppContext", parent=None) -> None:
        super().__init__(parent)
        self._ctx = app_context
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self._run_search)

        self.setWindowTitle("Papyrus Help Center")
        self.setMinimumSize(480, 340)
        self.resize(920, 640)

        self._build_ui()
        self._show_contents()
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
        self._tabs.addTab(self._build_tutorials_tab(), "Guided Walkthroughs")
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
        title = with_icon(QLabel("<b>Guided Research Walkthrough</b>", banner), "compass")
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
        progress = store.load_walkthrough(spec)
        if progress.completed:
            return "Review Walkthrough"
        if progress.started:
            return f"Resume (Step {max(0, spec.index_of(progress.step_id)) + 1} of {len(spec.steps)})"
        return "Start Walkthrough"

    def _build_topics_tab(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 8, 6, 6)
        layout.setSpacing(8)

        self._search_bar = QLineEdit()
        self._search_bar.setPlaceholderText("Search help, for example: read aloud, scan, no results")
        self._search_bar.textChanged.connect(self._on_search_changed)
        self._search_bar.setClearButtonEnabled(True)
        layout.addWidget(self._search_bar)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(4)
        self._list_label = QLabel("Contents")
        self._list_label.setObjectName("HelpListLabel")
        left_layout.addWidget(self._list_label)
        self._topic_list = QTreeWidget()
        self._topic_list.setObjectName("HelpTopicList")
        self._topic_list.setHeaderHidden(True)
        self._topic_list.setIndentation(14)
        self._topic_list.setAccessibleName("Help contents")
        self._topic_list.currentItemChanged.connect(self._on_list_selection_changed)
        self._topic_list.itemClicked.connect(self._toggle_group)
        left_layout.addWidget(self._topic_list, stretch=1)
        splitter.addWidget(left)
        self.page = HelpPage(self._ctx, self)
        self.page.link_followed.connect(self._follow)
        splitter.addWidget(self.page)
        splitter.setChildrenCollapsible(False)
        left.setMinimumWidth(150)

        splitter.setSizes([270, 650])
        layout.addWidget(splitter, stretch=1)
        return page

    def _build_tutorials_tab(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 8, 6, 6)
        layout.setSpacing(8)

        intro = QLabel(
            "Learn one thing at a time in your own project. The walkthrough opens in a dock beside your work.",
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
        self._launch_tut_btn = with_icon(QPushButton("Open Selected Walkthrough", page), "play")
        self._launch_tut_btn.setObjectName("HelpTutorialBtn")
        self._launch_tut_btn.clicked.connect(self._on_launch_selected_tutorial)
        btn_row.addWidget(self._launch_tut_btn)
        layout.addLayout(btn_row)

        self._populate_tutorials_list()
        return page

    def _populate_tutorials_list(self) -> None:
        self._tutorials_list.clear()
        hs = getattr(self._ctx, "help_service", None)
        reg = getattr(hs, "walkthroughs", None)
        store = getattr(hs, "progress_store", None)
        if reg is None:
            return
        for tut in reg.listed():
            done = store.load_walkthrough(tut).completed if store else False
            facts = [f"{tut.minutes} min"] * bool(tut.minutes) + [tut.category] + ["finished"] * done
            item = QListWidgetItem(f"{tut.title}  ({', '.join(facts)})")
            if done:
                with_icon(item, "check")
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

    def _show_contents(self) -> None:
        reg = self._get_registry()
        if not reg:
            return
        self._list_label.setText("Contents")
        self._topic_list.clear()
        for position, (category, groups) in enumerate(reg.contents()):
            top = self._group(self._topic_list, category)
            for name, topics in groups:
                parent = self._group(top, name) if name and len(groups) > 1 else top
                for topic in topics:
                    self._topic_item(parent, topic)
            top.setExpanded(position == 0)
            for index in range(top.childCount()):
                top.child(index).setExpanded(position == 0 and index == 0)
        if self.page.topic is None:
            self._select(next((topic for _c, groups in reg.contents() for _s, topics in groups for topic in topics), None))
        else:
            self._select(self.page.topic)

    @staticmethod
    def _group(parent, text: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent, [text])
        font = item.font(0)
        font.setBold(True)
        item.setFont(0, font)
        return item

    @staticmethod
    def _topic_item(parent, topic: "HelpTopic") -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent, [topic.title])
        item.setToolTip(0, topic.summary)
        item.setData(0, Qt.ItemDataRole.UserRole, topic.id)
        return item

    def _show_results(self, topics: List["HelpTopic"]) -> None:
        self._topic_list.clear()
        self._list_label.setText(f"Results ({len(topics)})" if topics else "Nothing found. Try another word.")
        for topic in topics:
            self._topic_item(self._topic_list, topic)
        if topics:
            self._topic_list.setCurrentItem(self._topic_list.topLevelItem(0))

    # ------------------------------------------------------------------
    # Interaction handlers
    # ------------------------------------------------------------------

    def _on_search_changed(self, _text: str) -> None:
        self._search_timer.start()

    def _run_search(self) -> None:
        text = self._search_bar.text().strip()
        reg = self._get_registry()
        if not reg:
            return
        if text:
            self._show_results(reg.search(text))
        else:
            self._show_contents()

    def _on_list_selection_changed(self, current: Optional[QTreeWidgetItem], _previous) -> None:
        reg = self._get_registry()
        topic = reg.get(current.data(0, Qt.ItemDataRole.UserRole) or "") if current and reg else None
        if topic is not None:
            self.page.show_topic(topic)

    def _toggle_group(self, item: QTreeWidgetItem, _column: int) -> None:
        """A click anywhere on a category opens it, not only on the small arrow."""
        if item.childCount():
            item.setExpanded(not item.isExpanded())

    def _select(self, topic: Optional["HelpTopic"]) -> None:
        """Show ``topic`` and, if it is in the list, its place there."""
        if topic is None:
            return
        found = self._topic_list.findItems("*", Qt.MatchFlag.MatchWildcard | Qt.MatchFlag.MatchRecursive)
        item = next((entry for entry in found if entry.data(0, Qt.ItemDataRole.UserRole) == topic.id), None)
        if item is not None:
            parent = item.parent()
            while parent is not None:
                parent.setExpanded(True)
                parent = parent.parent()
        self._topic_list.setCurrentItem(item)
        if item is not None:
            self._topic_list.scrollToItem(item)
        self.page.show_topic(topic)

    def _follow(self, kind: str, target: str) -> None:
        """Links in a page; only these kinds do anything."""
        from core.events.domains.help_events import HelpIntent, HelpPayload
        if kind == "topic":
            self.show_topic(target)
        elif kind == "settings":
            from gui.components.capability_gate import open_ai_setup
            open_ai_setup(self._ctx, target, self)
        elif kind == "tutorial":
            self._ctx.bus.help_action_requested.emit(HelpIntent.START_TUTORIAL, HelpPayload(tutorial_id=target))
            self.accept()
        elif kind == "walkthrough":
            self._on_open_walkthrough()
        elif kind == "dock":
            self._ctx.bus.help_action_requested.emit(HelpIntent.OPEN_DOCK, HelpPayload(dock_id=target))

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def show_topic(self, topic_id: str) -> None:
        """Jump directly to a topic by ID. Called by HelpGUICoordinator for F1/What's This?."""
        self._tabs.setCurrentIndex(0)
        reg = self._get_registry()
        topic = reg.get(topic_id) if reg else None
        if topic is None:
            return
        if self._search_bar.text():
            self._search_bar.blockSignals(True)
            self._search_bar.clear()
            self._search_bar.blockSignals(False)
            self._show_contents()
        self._select(topic)

    def show_tutorials_tab(self) -> None:
        """Switch directly to the list of walkthroughs."""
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
            QListWidget, QTreeWidget {{ background-color: {bg_panel}; color: {text}; border: 1px solid {border}; }}
            QTreeWidget::item {{ padding: 3px 0; }}
            QListWidget::item:selected, QTreeWidget::item:selected {{ background-color: {accent}; color: #ffffff; }}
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
        self.page.refresh()                     # icons and link colours follow the theme
