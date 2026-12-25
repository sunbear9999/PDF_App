"""Documents tab of the Methodology Library: list, details, search inside, import and upkeep."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
    QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from core.services.methodology.citations import page_label
from gui.components.artifact_actions import bind_artifact_action
from gui.components.artifact_tasks import ArtifactTaskRunner

STATUS = {"ready": "Ready", "indexing": "Waiting to be indexed", "needs_ocr": "Scanned: needs text recognition (OCR)",
          "failed": "Could not be read", "missing": "File missing"}
ROLE = Qt.ItemDataRole.UserRole
EDIT_FIELDS = (("title", "Title"), ("authors", "Authors (separate with ;)"), ("publisher", "Publisher"),
               ("published", "Date or edition"), ("source_url", "Web address"), ("licence", "Licence"),
               ("licence_url", "Licence address"), ("attribution", "Attribution"))


def file_filter(extensions: List[str]) -> str:
    return f"Documents ({' '.join('*' + e for e in extensions)})"


class DocumentsTab(QWidget):
    def __init__(self, dialog: Any) -> None:
        super().__init__(dialog)
        self.dialog, self.ctx = dialog, dialog.ctx
        self._extensions: List[str] = []
        self.search_runner = ArtifactTaskRunner(self.ctx, self, service_name="methodology_service")
        self.search_runner.completed.connect(self._show_results)
        self.search_runner.failed.connect(dialog.say)
        self._typing = QTimer(self)
        self._typing.setSingleShot(True)
        self._typing.setInterval(250)
        self._typing.timeout.connect(self._search)
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.add = QPushButton("Add documents…", self)
        self.find = QLineEdit(self)
        self.find.setPlaceholderText("Search inside the library")
        self.find.setClearButtonEnabled(True)
        self.find.setAccessibleName("Search inside the library")
        self.meaning = QPushButton("Prepare meaning search", self)
        self.restore = QPushButton("Restore included books", self)
        for widget, stretch in ((self.add, 0), (self.find, 1), (self.meaning, 0), (self.restore, 0)):
            row.addWidget(widget, stretch)
        layout.addLayout(row)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.stack = QStackedWidget(splitter)
        self.table = QTreeWidget(self.stack)
        self.table.setHeaderLabels(["Title", "Status", "Meaning search", "Profiles"])
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setAccessibleName("Library documents")
        self.table.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.header().setStretchLastSection(False)
        self.results = QListWidget(self.stack)
        self.results.setWordWrap(True)
        self.results.setAccessibleName("Passages found")
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.results)
        splitter.addWidget(self.stack)
        splitter.addWidget(self._details(splitter))
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)
        self.table.itemSelectionChanged.connect(self._show_details)
        self.table.itemActivated.connect(lambda *_: self._read())
        self.results.itemActivated.connect(lambda item: self._open_result(item))
        self.find.textChanged.connect(lambda _text: self._typing.start())
        self.meaning.clicked.connect(lambda: self.dialog.service.tasks.prepare_meaning())
        self.restore.clicked.connect(lambda: self.dialog.service.tasks.restore_included())
        self.add.clicked.connect(self.add_documents)
        bind_artifact_action(self.ctx, self, "methodology.add_documents", "Add documents", self.add_documents,
                             "toolbar:methodology", None)
        bind_artifact_action(self.ctx, self, "methodology.search", "Search inside the library", self._focus_search,
                             "toolbar:methodology", None)
        for button in (self.add, self.meaning, self.restore):
            button.setAutoDefault(False)

    def _details(self, parent: QWidget) -> QWidget:
        area = QScrollArea(parent)
        area.setWidgetResizable(True)
        page = QWidget(area)
        layout = QVBoxLayout(page)
        self.info = QLabel("Select a document.", page)
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                          | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        layout.addWidget(self.info)
        grid = QGridLayout()
        self.buttons: Dict[str, QPushButton] = {}
        for index, (key, text, tip, slot) in enumerate((
                ("read", "Read", "Open this document in the reader.", self._read),
                ("edit", "Edit details…", "Change title, authors and licence.", self._edit),
                ("replace", "Replace file…", "Use another file. Earlier citations keep opening the old one.", self._replace),
                ("reindex", "Index again", "Read the document again and rebuild its search index.", self._reindex),
                ("ocr", "Recognise text (OCR)", "Make a scanned PDF searchable. The library's copy is used; your original "
                                                "file is not changed.", self._ocr),
                ("remove", "Remove…", "Take this document out of the library and every profile.", self._remove))):
            button = QPushButton(text, page)
            button.setToolTip(tip)
            button.setAutoDefault(False)
            button.setEnabled(False)
            button.clicked.connect(slot)
            self.buttons[key] = button
            grid.addWidget(button, index // 2, index % 2)
        layout.addLayout(grid)
        layout.addStretch(1)
        area.setWidget(page)
        return area

    # ---------------------------------------------------------------- state
    def show_overview(self, overview: Dict[str, Any]) -> None:
        chosen = (self.current() or {}).get("id", "")
        self._extensions = overview.get("extensions") or []
        self._profiles = overview.get("profiles") or []
        self.table.clear()
        for document in overview.get("documents") or []:
            meaning = document["meaning"]
            ready = document["status"] == "ready"
            text = "" if not ready else "Ready" if meaning["done"] >= meaning["total"] else \
                f"{meaning['done']} of {meaning['total']}" if meaning["done"] else "Keywords only"
            item = QTreeWidgetItem([document["title"], STATUS.get(document["status"], document["status"]), text,
                                    str(document["profile_count"])])
            item.setData(0, ROLE, document)
            item.setToolTip(0, document["title"])
            item.setToolTip(1, document.get("error") or "")
            self.table.addTopLevelItem(item)
        for column in (1, 2, 3):
            self.table.resizeColumnToContents(column)
        self.select(chosen)
        missing = overview.get("missing_vectors") or 0
        available = bool(overview.get("meaning_available"))
        self.meaning.setEnabled(available and missing > 0)
        self.meaning.setToolTip(
            "Choose an embedding model in AI Setup to search by meaning as well as keywords." if not available else
            f"{missing} passages still need preparing. This runs in the background." if missing else
            "Meaning search is ready for every document.")
        held = {d["id"] for d in overview.get("documents") or [] if d["status"] == "ready"}
        included = {d["id"] for d in self.dialog.service.bundled.manifest().get("documents", [])}
        self.restore.setVisible(bool(included - held))

    def current(self) -> Optional[Dict[str, Any]]:
        items = self.table.selectedItems()
        return items[0].data(0, ROLE) if items else None

    def select(self, source_id: str) -> None:
        for row in range(self.table.topLevelItemCount()):
            item = self.table.topLevelItem(row)
            if item.data(0, ROLE)["id"] == source_id:
                self.table.setCurrentItem(item)
                return
        self._show_details()

    def _show_details(self) -> None:
        document = self.current()
        for button in self.buttons.values():
            button.setEnabled(document is not None)
        if document is None:
            self.info.setText("Select a document to see its details and licence.")
            return
        has_file = document["status"] != "missing"
        self.info.setText(_describe(document, self._profiles))
        self.buttons["read"].setEnabled(document["status"] == "ready")
        self.buttons["edit"].setEnabled(document["origin"] != "bundled")
        self.buttons["replace"].setEnabled(document["origin"] != "bundled")
        self.buttons["replace"].setText("Replace file…" if has_file else "Attach file…")
        self.buttons["reindex"].setEnabled(has_file)
        self.buttons["ocr"].setEnabled(document["status"] == "needs_ocr")

    # -------------------------------------------------------------- commands
    def add_documents(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Add methodology documents", "", file_filter(self._extensions))
        if paths:
            self.dialog.service.tasks.import_files(paths)

    def _focus_search(self) -> None:
        self.find.setFocus()

    def _read(self) -> None:
        document = self.current()
        if document and document["status"] == "ready":
            self.dialog.opener.open_document(document["id"])

    def _edit(self) -> None:
        document = self.current()
        dialog = _DetailsDialog(document, self)
        if self._run_modal(dialog):
            self.dialog.edits.submit("update_metadata", source_id=document["id"], values=dialog.values())

    def _replace(self) -> None:
        document = self.current()
        path, _ = QFileDialog.getOpenFileName(self, f"File for “{document['title']}”", "", file_filter(self._extensions))
        if path:
            self.dialog.service.tasks.replace(document["id"], path)

    def _reindex(self) -> None:
        self.dialog.service.tasks.reindex(self.current()["id"])

    def _ocr(self) -> None:
        self.dialog.service.tasks.recognise_text(self.current()["id"])

    def _remove(self) -> None:
        document = self.current()
        used = document["profile_count"]
        answer = QMessageBox.question(
            self, "Remove document", f"Remove “{document['title']}” from the library?\n\n"
            f"Its copy and search index are deleted{f' and it leaves {used} profile(s)' if used else ''}. Your original file "
            "is not touched. Earlier answers keep the quoted passages but can no longer open them.")
        if answer == QMessageBox.StandardButton.Yes:
            self.dialog.edits.submit("remove_document", source_id=document["id"])

    def _run_modal(self, dialog: QDialog) -> bool:
        from gui.managers.dialog_manager import exec_as_modal
        return exec_as_modal(dialog) == QDialog.DialogCode.Accepted

    # ---------------------------------------------------------------- search
    def _search(self) -> None:
        text = self.find.text().strip()
        self.stack.setCurrentWidget(self.results if text else self.table)
        if text:
            self.search_runner.start("search", text=text)

    def _show_results(self, _operation: str) -> None:
        self.results.clear()
        for passage in self.search_runner.result or []:
            where = ", ".join(p for p in (" › ".join(passage["section"][-2:]), page_label(passage["location"])) if p)
            excerpt = " ".join(passage["text"].split())[:240]
            item = QListWidgetItem(f"{passage['source']['title']} · {where}\n{excerpt}…")
            item.setData(ROLE, passage)
            self.results.addItem(item)
        self.dialog.say(f"{self.results.count()} passages found. Press Enter or double-click to open one."
                        if self.results.count() else "No passage contains all of these words.")

    def _open_result(self, item: QListWidgetItem) -> None:
        passage = item.data(ROLE)
        self.dialog.opener.open_card({"kind": "methodology", "passage_id": passage["id"], "text": passage["text"],
                                      "version_id": passage["version_id"], "page_index": passage["location"].get("page")})

    def shutdown(self) -> None:
        self.search_runner.shutdown()


class _DetailsDialog(QDialog):
    def __init__(self, document: Dict[str, Any], parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Document details")
        self.resize(520, 0)
        layout = QFormLayout(self)
        self.fields: Dict[str, Any] = {}
        for key, label in EDIT_FIELDS:
            value = document["metadata"].get(key) or ""
            text = "; ".join(value) if isinstance(value, list) else str(value)
            field = QPlainTextEdit(text, self) if key == "attribution" else QLineEdit(text, self)
            if key == "attribution":
                field.setFixedHeight(70)
                field.setTabChangesFocus(True)
            self.fields[key] = field
            layout.addRow(label, field)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, self)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        save = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        self.fields["title"].textChanged.connect(lambda text: save.setEnabled(bool(text.strip())))

    def values(self) -> Dict[str, Any]:
        found = {key: (field.toPlainText() if isinstance(field, QPlainTextEdit) else field.text()).strip()
                 for key, field in self.fields.items()}
        found["authors"] = [name.strip() for name in found["authors"].split(";") if name.strip()]
        return found


def _describe(document: Dict[str, Any], profiles: List[Dict[str, Any]]) -> str:
    details = document["metadata"]
    used = [p["name"] for p in profiles if any(link["source_id"] == document["id"] for link in p["sources"])]
    rows = [("", document["title"]), ("Authors", ", ".join(details.get("authors") or [])),
            ("Publisher", details.get("publisher")), ("Date or edition", details.get("published")),
            ("Status", STATUS.get(document["status"], "") + (f". {document['error']}" if document.get("error") else "")),
            ("Passages", str(document["passage_count"]) if document.get("passage_count") else ""),
            ("Used in", ", ".join(used) or "no profile"),
            ("Licence", details.get("licence") or details.get("stated_rights") or "not recorded"),
            ("Licence address", details.get("licence_url")), ("Attribution", details.get("attribution")),
            ("Changes made", details.get("modifications")), ("Source", details.get("source_url")),
            ("Original file", details.get("original_name")),
            ("Origin", "Included with Papyrus" if document["origin"] == "bundled" else "Added by you or a pack")]
    return "\n".join(f"{name}: {value}" if name else str(value) for name, value in rows if value)


__all__ = ["DocumentsTab", "file_filter"]
