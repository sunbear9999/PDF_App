"""Choose project entities for the workspace: search, sort, filter, pick across pages.

Replaces the Inbox's unsorted "entities" list. Pages come from ``ArtifactQuery`` (the same
ordering and filters as the Intelligence Dock) off the Qt thread; ticks are kept across
pages, searches and filters, and "Add" sends them through ``IMPORT_GRAPH`` with their
ontology type (Person/Org, Concept, Language, Event, ...), optionally with evidence quotes.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout)

from core.registries.intelligence_view_registry import ENTITY_SORTS, SORT_LABELS
from gui.components.send_to_workspace import emit_graph, send_runner
from gui.theme.theme import ThemeManager
from gui.utils.dialog_helpers import style_dialog_with_theme
from gui.utils.window_fit import fit_to_screen

PAGE = 25
SEARCH_DELAY_MS = 250
REVIEW_CHOICES = (("Any review state", []), ("Verified only", ["verified", "corrected"]), ("Unreviewed only", ["unreviewed"]))


def _type_label(ontology_type):
    return ontology_type.replace("entity.", "").replace("_", " ").replace("person org", "person/org").title()


class WorkspaceEntityPicker(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.chosen = {}          # artifact id → row, kept across pages and filters
        self.cursor, self._mode = "", "query"
        self.setWindowTitle("Choose Entities for the Workspace")
        self.resize(640, 560)
        layout = QVBoxLayout(self)
        filters = QHBoxLayout()
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Search names…")
        self.search.setClearButtonEnabled(True)
        filters.addWidget(self.search, 2)
        self.type_combo = QComboBox(self)
        self.type_combo.addItem("All types", "")
        filters.addWidget(self.type_combo, 1)
        self.source_combo = QComboBox(self)
        self.source_combo.addItem("All documents", "")
        for source in self._sources():
            self.source_combo.addItem(source.get("title") or source.get("path") or source["id"], source["id"])
        filters.addWidget(self.source_combo, 1)
        layout.addLayout(filters)
        options = QHBoxLayout()
        self.sort_combo = QComboBox(self)
        for key in ENTITY_SORTS:
            self.sort_combo.addItem(SORT_LABELS.get(key, key), key)
        options.addWidget(QLabel("Sort:", self))
        options.addWidget(self.sort_combo)
        self.review_combo = QComboBox(self)
        for label, states in REVIEW_CHOICES:
            self.review_combo.addItem(label, states)
        options.addWidget(self.review_combo)
        options.addStretch(1)
        layout.addLayout(options)
        self.list = QListWidget(self)
        self.list.itemChanged.connect(self._ticked)
        layout.addWidget(self.list, 1)
        footer = QHBoxLayout()
        self.status = QLabel(self)
        footer.addWidget(self.status, 1)
        self.more_button = QPushButton("Load more", self)
        self.more_button.clicked.connect(self.load_more)
        footer.addWidget(self.more_button)
        layout.addLayout(footer)
        actions = QHBoxLayout()
        self.page_button = QPushButton("Tick all shown", self)
        self.page_button.clicked.connect(self.tick_all_shown)
        actions.addWidget(self.page_button)
        self.evidence = QCheckBox("Include evidence (up to 3 quotes each)", self)
        actions.addWidget(self.evidence)
        actions.addStretch(1)
        self.add_button = QPushButton("Add to board", self)
        self.add_button.setDefault(True)
        self.add_button.clicked.connect(self.add)
        actions.addWidget(self.add_button)
        close = QPushButton("Close", self)
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        layout.addLayout(actions)
        self.runner = send_runner(ctx, self)
        self.runner.completed.connect(self._completed)
        self.runner.failed.connect(lambda error: self.status.setText(str(error)))
        self._timer = QTimer(self, singleShot=True, interval=SEARCH_DELAY_MS, timeout=self.refresh)
        self.search.textChanged.connect(lambda *_: self._timer.start())
        for combo in (self.type_combo, self.source_combo, self.sort_combo, self.review_combo):
            combo.currentIndexChanged.connect(lambda *_: self.refresh())
        self._update_buttons()
        style_dialog_with_theme(self, ThemeManager().get_theme())
        self.refresh()

    def _sources(self):
        pm = getattr(self.ctx, "project_manager", None)
        try:
            return [s for s in (pm.list_sources() if pm else []) if not (s.get("state") or {}).get("is_removed")]
        except Exception:
            return []

    # -- querying ------------------------------------------------------------
    def _arguments(self, cursor=""):
        entity_type, source = self.type_combo.currentData(), self.source_combo.currentData()
        return {"text": self.search.text(), "entity_types": [entity_type] if entity_type else [],
                "source_ids": [source] if source else [], "review_states": self.review_combo.currentData() or [],
                "order_by": self.sort_combo.currentData() or "mentions_desc", "cursor": cursor, "limit": PAGE}

    def refresh(self):
        self.list.clear()
        self.cursor = ""
        self.status.setText("Loading…")
        self._mode = "query"
        self.runner.start("entity_page", **self._arguments())

    def load_more(self):
        if self.cursor:
            self._mode = "more"
            self.runner.start("entity_page", **self._arguments(self.cursor))

    def _completed(self, operation):
        result = self.runner.result or {}
        if operation == "send_graph":
            if emit_graph(self.ctx, result):
                count = len(self.chosen)
                self.status.setText(f"Added {count} to the board.")
                self.chosen.clear()
                for index in range(self.list.count()):
                    self.list.item(index).setCheckState(Qt.CheckState.Unchecked)
            self._update_buttons()
            return
        self.show_page(result, append=self._mode == "more")

    def show_page(self, result, append=False):
        if not append:
            self.list.clear()
            self._fill_types(result.get("facets") or {})
        self.list.blockSignals(True)
        for row in result.get("items") or []:
            metadata = row.get("metadata") or {}
            mentions = metadata.get("project_mention_count") or metadata.get("mention_count") or 0
            text = (f"{row.get('exact_text', '')}  —  {metadata.get('entity_type') or 'Entity'} → "
                    f"{_type_label(row.get('ontology_type') or 'entity.concept')}  ·  {mentions} mentions")
            item = QListWidgetItem(text, self.list)
            item.setData(Qt.ItemDataRole.UserRole, row)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if row["artifact_id"] in self.chosen else Qt.CheckState.Unchecked)
        self.list.blockSignals(False)
        self.cursor = result.get("next_cursor") or ""
        self._update_buttons()

    def _fill_types(self, facets):
        if not facets or self.type_combo.count() > 1:
            return
        self.type_combo.blockSignals(True)
        for name, count in sorted(facets.items(), key=lambda pair: (-pair[1], str(pair[0]))):
            if name:
                self.type_combo.addItem(f"{name} ({count})", name)
        self.type_combo.blockSignals(False)

    # -- choosing ------------------------------------------------------------
    def _ticked(self, item):
        row = item.data(Qt.ItemDataRole.UserRole) or {}
        if not row:
            return
        if item.checkState() == Qt.CheckState.Checked:
            self.chosen[row["artifact_id"]] = row
        else:
            self.chosen.pop(row["artifact_id"], None)
        self._update_buttons()

    def tick_all_shown(self):
        for index in range(self.list.count()):
            self.list.item(index).setCheckState(Qt.CheckState.Checked)

    def _update_buttons(self):
        shown = self.list.count()
        self.status.setText(f"{shown} shown · {len(self.chosen)} chosen" + (" · more available" if self.cursor else ""))
        self.more_button.setEnabled(bool(self.cursor))
        self.add_button.setEnabled(bool(self.chosen))

    def add(self):
        if self.chosen:
            self.status.setText("Adding…")
            self.runner.start("send_graph", rows=list(self.chosen.values()), with_evidence=self.evidence.isChecked())

    def closeEvent(self, event):
        self.runner.shutdown()
        super().closeEvent(event)


def open_entity_picker(ctx, parent=None):
    dialog = WorkspaceEntityPicker(ctx, parent)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    fit_to_screen(dialog).show()
    return dialog
