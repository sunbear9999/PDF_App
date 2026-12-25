"""Reconnect documents whose files were moved: search a folder, see why each file matches, decide."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget)

from core.services.project.source_relink_service import DIFFERENT, LOCATE_ACTION, SAME, UNKNOWN
from gui.components.artifact_tasks import ArtifactTaskRunner

KEY = "missing_files"
ACTION_ID = "app.locate_missing"
PATH, FOUND = Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1
MATCH_TEXT = {SAME: "Same file", DIFFERENT: "Same name, different contents",
              UNKNOWN: "Same name; contents cannot be compared"}
CHOSEN_TEXT = {SAME: "Same file", DIFFERENT: "Chosen by you; different contents",
               UNKNOWN: "Chosen by you; contents cannot be compared"}


class MissingFilesDialog(QDialog):
    def __init__(self, app_context: Any, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._service = app_context.source_relink_service
        self.setWindowTitle("Locate missing files")
        self.resize(720, 420)
        self.runner = ArtifactTaskRunner(app_context, self, service_name="source_relink_service")
        self.runner.completed.connect(self._completed)
        self.runner.failed.connect(lambda message: self._say(f"That did not work: {message}"))
        self.runner.busy_changed.connect(self._refresh_buttons)
        layout = QVBoxLayout(self)
        layout.addWidget(self._label("These documents are not where the project expects them. Notes, highlights and "
                                     "results are kept, and are used again once a document is reconnected."))
        self.tree = QTreeWidget(self)
        self.tree.setAccessibleName("Missing documents")
        self.tree.setRootIsDecorated(False)
        self.tree.setHeaderLabels(["Document", "Found file", "Match"])
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tree.itemChanged.connect(self._refresh_buttons)
        self.tree.currentItemChanged.connect(self._refresh_buttons)
        layout.addWidget(self.tree)
        self.status = self._label("")
        layout.addWidget(self.status)
        self.search_button = self._button("Search a folder…", self._search)
        self.choose_button = self._button("Choose file for selected…", self._choose)
        self.apply_button = self._button("Reconnect ticked", self._apply)
        close = self._button("Close", self.close)
        row = QHBoxLayout()
        for button in (self.search_button, self.choose_button):
            row.addWidget(button)
        row.addStretch()
        row.addWidget(self.apply_button)
        row.addWidget(close)
        layout.addLayout(row)
        self.finished.connect(lambda _result: self.runner.shutdown())
        self._reload()

    def _label(self, text: str) -> QLabel:
        label = QLabel(self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(text)
        label.setWordWrap(True)
        return label

    def _button(self, text: str, slot) -> QPushButton:
        button = QPushButton(text, self)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def _say(self, text: str) -> None:
        self.status.setText(text)

    def _items(self) -> List[QTreeWidgetItem]:
        return [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]

    def _reload(self) -> None:
        self._say("Looking for missing documents…")
        self.runner.start("missing")

    def _fill(self, missing: List[Dict[str, Any]]) -> None:
        self.tree.clear()
        for source in missing:
            item = QTreeWidgetItem([source["name"], "Not found yet", ""])
            item.setData(0, PATH, source["path"])
            item.setToolTip(0, f"Expected at {source['path']}")
            self.tree.addTopLevelItem(item)
        if missing:
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self.tree.resizeColumnToContents(0)
        self._say(f"{len(missing)} missing." if missing else "Every document in this project was found.")
        self._refresh_buttons()

    def _search(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Folder to search, including the folders inside it")
        if folder:
            self._say("Searching…")
            self.runner.start("search", folder=folder)

    def _choose(self) -> None:
        item = self.tree.currentItem()
        path, _ = QFileDialog.getOpenFileName(self, f"Choose the file for {item.text(0)}") if item else ("", "")
        if path:
            self.runner.start("check_file", old_path=item.data(0, PATH), new_path=path)

    def _apply(self) -> None:
        pairs = [(i.data(0, PATH), i.data(0, FOUND)) for i in self._ticked()]
        if pairs:
            self._say("Reconnecting. A copy of the project is saved first…")
            self.runner.start("apply", pairs=pairs)

    def _ticked(self) -> List[QTreeWidgetItem]:
        return [i for i in self._items() if i.data(0, FOUND) and i.checkState(0) == Qt.CheckState.Checked]

    def _completed(self, operation: str) -> None:
        result = self.runner.result
        if operation == "missing":
            self._fill(result)
        elif operation == "apply":
            self._reload()
        else:
            self._show_proposals(result, chosen=operation == "check_file")

    def _show_proposals(self, proposals: List[Any], chosen: bool) -> None:
        by_path = {proposal.old_path: proposal for proposal in proposals}
        for item in self._items():
            proposal = by_path.get(item.data(0, PATH))
            if proposal is None:
                continue
            item.setData(0, FOUND, proposal.new_path)
            item.setText(1, proposal.new_path)
            item.setToolTip(1, proposal.new_path)
            item.setText(2, (CHOSEN_TEXT if chosen else MATCH_TEXT)[proposal.match])
            # Only identical contents are ticked for the user; a matching name alone is not proof.
            ticked = proposal.match == SAME or chosen
            item.setCheckState(0, Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
        self._say(f"Found {len(proposals)}. Files with the same contents are ticked; check the others before ticking them."
                  if proposals else "No file with a matching name was found there.")
        self._refresh_buttons()

    def _refresh_buttons(self, *_args) -> None:
        idle = not self.runner.busy
        self.search_button.setEnabled(idle and bool(self._items()))
        self.choose_button.setEnabled(idle and self.tree.currentItem() is not None)
        self.apply_button.setEnabled(idle and bool(self._ticked()))


def open_missing_files(app_context: Any, parent: Optional[QWidget] = None) -> Optional[QDialog]:
    manager = getattr(app_context, "dialog_manager", None)
    if manager is None or getattr(app_context, "source_relink_service", None) is None:
        return None
    return manager.show(MissingFilesDialog, key=KEY, singleton=True,
                        factory=lambda: MissingFilesDialog(app_context, parent=parent))


def install(app_context: Any, window: QWidget) -> None:
    """The button on the "Documents not found" notice, and the command."""
    notices, keys = getattr(app_context, "notification_service", None), getattr(app_context, "keybinding_registry", None)
    if notices is not None:
        notices.register_action(LOCATE_ACTION, lambda _payload: open_missing_files(app_context, window), on_ui=True)
    if keys is not None:
        keys.bind(ACTION_ID, lambda *_: open_missing_files(app_context, window), window)
