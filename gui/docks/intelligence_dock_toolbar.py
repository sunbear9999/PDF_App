"""The Intelligence dock's top row: follow reading, scope, search, refresh, Review (n) and ⋯.

Follow reading moves the scope to whichever source is opened or switched to;
choosing a scope by hand pins it (following turns off). Review counts what is
waiting in every queue for the current scope, off Qt and only while the dock is
visible and no review window is open; its menu opens a chosen queue. Less
frequent and destructive commands live in the ⋯ menu, Purge last and apart.
"""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QMenu, QToolButton

from gui.components.artifact_actions import bind_artifact_action
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.components.icon_buttons import iconize
from gui.components.source_scope_combo import SourceScopeCombo
from gui.icons import with_icon

COUNT_QUIET_MS = 3000          # recount once edits pause, never per edit
MIN_SCOPE_CHARS = 4            # the scope combo and search box shrink this far in a narrow dock
MIN_SEARCH_PX = 60
REVIEW_KEY = "intelligence_review"
FOLLOW_TIP = ("Follow reading: the scope switches to the source you open. "
              "Choosing a scope yourself pins it; turn this on again to follow.")


class IntelligenceDockToolbar(QObject):
    def __init__(self, dock) -> None:
        super().__init__(dock)
        self.dock, self.ctx = dock, dock.ctx
        self._paths, self._pending_path, self._counts, self._review_dialog = {}, "", None, None
        self.layout = QHBoxLayout()
        self.layout.setSpacing(4)
        self._build_scope()
        self._build_buttons()
        self.counter = ArtifactTaskRunner(self.ctx, self, service_name="review_summary_service")
        self.counter.completed.connect(self._counted)
        self.counter.failed.connect(lambda error: self.review.setToolTip(f"Could not count review items: {error}"))
        self.count_timer = QTimer(self)
        self.count_timer.setSingleShot(True)
        self.count_timer.setInterval(COUNT_QUIET_MS)
        self.count_timer.timeout.connect(self.recount)
        bus = getattr(self.ctx, "bus", None)
        self._connections = []
        for name, slot in (("source_switched", self._on_switched),
                           ("intelligence_state_changed", self._changed)):
            signal = getattr(bus, name, None)
            if signal is not None:
                signal.connect(slot, Qt.ConnectionType.QueuedConnection)
                self._connections.append((signal, slot))

    # ------------------------------------------------------------------ build

    def _build_scope(self) -> None:
        dock = self.dock
        self.follow = QToolButton(dock)
        self.follow.setCheckable(True)
        self.follow.setChecked(True)
        self.follow.setAutoRaise(True)
        self.follow.toggled.connect(self._follow_toggled)
        bind_artifact_action(self.ctx, dock, "intelligence.follow_reading", "Follow Reading",
                             self.toggle_follow, "toolbar:intelligence", self.follow)
        self._follow_toggled(True)        # symbol and tooltip for the initial state
        self.layout.addWidget(self.follow)
        self.scope = SourceScopeCombo(self.ctx, dock)
        self.scope.setToolTip("Which sources the tabs show: the whole project or one source.")
        self.scope.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.scope.setMinimumContentsLength(MIN_SCOPE_CHARS)      # a narrow dock elides the source name
        self.scope.activated.connect(self._scope_chosen)          # user choices only, not programmatic
        self.scope.currentIndexChanged.connect(lambda *_: self.schedule_count())
        self.layout.addWidget(self.scope, 2)
        self.search = QLineEdit(dock)
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Search this tab…")
        self.search.setMinimumWidth(MIN_SEARCH_PX)
        self.search.setToolTip("Search the rows of the current tab, across all pages (names, text and details).")
        self.layout.addWidget(self.search, 2)

    def _build_buttons(self) -> None:
        dock = self.dock
        refresh = QToolButton(dock)
        refresh.clicked.connect(dock.refresh)
        iconize(refresh, "refresh", "Refresh", "Reload this tab from the project.")
        self.layout.addWidget(refresh)
        self.review = QToolButton(dock)
        self.review.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.review.setMenu(QMenu(self.review))
        self.review.menu().aboutToShow.connect(self._fill_review_menu)
        self.review.clicked.connect(self.open_fullest_review)
        self.review.setAccessibleName("Review")
        bind_artifact_action(self.ctx, dock, "intelligence.review_issues", "Review issues",
                             self.open_fullest_review, "toolbar:intelligence")
        self._connections_tip = bind_artifact_action(self.ctx, dock, "intelligence.review_connections",
                                                     "Review Connections", dock._review_connections,
                                                     "toolbar:intelligence")
        self._show_count(None)
        self.layout.addWidget(self.review)
        self.more = QToolButton(dock)
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        with_icon(self.more, "more", "")
        self.more.setAccessibleName("More Intelligence commands")
        self.more.setToolTip("More: run missing stages, processing details, purge.")
        self.more.setMenu(self._more_menu())
        self.layout.addWidget(self.more)

    def _more_menu(self) -> QMenu:
        dock, menu = self.dock, QMenu(self.dock)
        for identity, label, name, text, slot in (
                ("intelligence.backfill", "Run Missing Stages", "lightning", "Run missing stages", dock._backfill),
                ("intelligence.processing", "Processing", "settings", "Processing details…", dock._processing),
                ("intelligence.toggle_page_panel", "Show On This Page", "document", "Go to “On this page”", dock.toggle_page_panel)):
            action = menu.addAction(text)
            action.triggered.connect(slot)
            bind_artifact_action(self.ctx, dock, identity, label, slot, "toolbar:intelligence", action)
            with_icon(action, name, text)
        menu.addSeparator()
        purge = with_icon(menu.addAction("Purge source intelligence…"), "warning")
        purge.triggered.connect(dock._purge_source)
        bind_artifact_action(self.ctx, dock, "intelligence.purge_source", "Purge Source Intelligence",
                             dock._purge_source, "toolbar:intelligence", purge)
        with_icon(purge, "warning", "Purge source intelligence…")
        menu.setToolTipsVisible(True)
        return menu

    # --------------------------------------------------------------- following

    def set_sources(self, sources) -> None:
        self._paths = {s.get("path"): s.get("id") for s in sources or [] if s.get("path") and s.get("id")}
        if self._pending_path and self.follow.isChecked():
            self._apply_path(self._pending_path)

    def _on_switched(self, _event, payload) -> None:
        self._pending_path = getattr(payload, "path", "") or ""
        if self.follow.isChecked():
            self._apply_path(self._pending_path)

    def _apply_path(self, path: str) -> None:
        source_id = self._paths.get(path)
        if not source_id:
            return                         # not a project source yet; applied when sources load
        index = self.scope.findData(source_id)
        if index >= 0 and index != self.scope.currentIndex():
            self.scope.setCurrentIndex(index)
        self._pending_path = ""

    def _scope_chosen(self, _index) -> None:
        if self.follow.isChecked():
            self.follow.setChecked(False)  # a hand-picked scope is pinned

    def toggle_follow(self) -> None:
        self.follow.toggle()

    def _follow_toggled(self, on: bool) -> None:
        with_icon(self.follow, "book" if on else "pin", "")
        self.follow.setToolTip(FOLLOW_TIP if on else "Pinned: the scope stays as chosen. Click to follow reading again.")
        if on and self._pending_path:
            self._apply_path(self._pending_path)

    # ----------------------------------------------------------------- review

    def _changed(self, *_args) -> None:
        self.count_timer.start()

    def schedule_count(self) -> None:
        self.count_timer.start(0 if self._counts is None else COUNT_QUIET_MS)

    def recount(self) -> None:
        if not self.dock.isVisible() or self._reviewing():
            return                         # counted again when shown or when the review window closes
        self.counter.start("review_counts", source_id=self.scope.currentData() or "")

    def _reviewing(self) -> bool:
        dialog = self._review_dialog
        return dialog is not None and shiboken6.isValid(dialog) and dialog.isVisible()

    def _counted(self, _operation) -> None:
        result, self.counter.result = self.counter.result, None
        if isinstance(result, dict) and result.get("source_id", "") == (self.scope.currentData() or ""):
            self._counts = result
            self._show_count(result)

    def _show_count(self, result) -> None:
        if result is None:
            self.review.setText("Review")
            self.review.setToolTip("Work through items the system is unsure about. Counting…")
            return
        total = f"{result['total']}+" if result.get("capped") else str(result["total"])
        with_icon(self.review, "" if result["total"] else "check", f"Review ({total})" if result["total"] else "Review")
        where = "this source" if result.get("source_id") else "the whole project"
        lines = [f"{q['label']}: {q['count'] if q['count'] is not None else 'not counted'}" for q in result["queues"]]
        self.review.setToolTip(f"Items waiting for your review in {where}.\n" + "\n".join(lines)
                               + "\nClick to start with the fullest queue; the arrow lists every queue.")

    def _fill_review_menu(self) -> None:
        menu = self.review.menu()
        menu.clear()
        registry = getattr(self.ctx, "intelligence_review_registry", None) or getattr(
            getattr(self.ctx, "artifact_service", None), "review_registry", None)
        counts = {q["id"]: q["count"] for q in (self._counts or {}).get("queues", [])}
        for spec in registry.all() if registry else []:
            count = counts.get(spec.id)
            action = menu.addAction(spec.label + (f" ({count})" if count is not None else ""))
            action.setToolTip(spec.description)
            action.triggered.connect(lambda _=False, issue=spec.id: self.open_review(issue))
        menu.addSeparator()
        connections = menu.addAction("Review connections between entities…")
        connections.triggered.connect(self.dock._review_connections)
        connections.setToolTip(self._connections_tip)
        menu.addAction("Count again").triggered.connect(self.recount)
        menu.setToolTipsVisible(True)

    def open_fullest_review(self) -> None:
        self.open_review()

    def open_review(self, issue_id: str = "") -> None:
        if not issue_id and self._counts:
            fullest = max(self._counts["queues"], key=lambda q: q["count"] or 0, default=None)
            issue_id = fullest["id"] if fullest and fullest["count"] else ""
        manager = getattr(self.ctx, "dialog_manager", None)
        if manager is None:
            self.dock.nav_status.setText("The review dialog requires the app's DialogManager.")
            return
        from gui.components.dialogs.intelligence_review_dialog import IntelligenceReviewDialog
        dialog = manager.show(IntelligenceReviewDialog, key=REVIEW_KEY, singleton=True,
                              factory=lambda: IntelligenceReviewDialog(self.ctx, parent=self.dock))
        if dialog is None:
            return
        if dialog is not self._review_dialog:
            self._review_dialog = dialog
            dialog.finished.connect(lambda *_: self.schedule_count())
        if issue_id:
            dialog.set_queue(issue_id)
        dialog.set_source(self.scope.currentData())

    def shutdown(self) -> None:
        self.count_timer.stop()
        for signal, slot in self._connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._connections = []
        self.counter.shutdown()
