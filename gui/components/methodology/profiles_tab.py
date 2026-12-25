"""Profiles tab of the Methodology Library: make, edit, share and choose profiles."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget)

from gui.components.artifact_actions import bind_artifact_action
from gui.components.methodology import pack_actions
from gui.components.methodology.documents_tab import ROLE, STATUS, file_filter

PRIORITIES = ((2, "Highest"), (1, "High"), (0, "Normal"), (-1, "Low"), (-2, "Lowest"))
GUIDANCE_HINT = ("Optional. Your own instructions for answers with this profile, e.g. “I work with oral histories; explain "
                 "how to handle memory and reliability.” Sent to the model as your preference, not as a source.")


class ProfilesTab(QWidget):
    def __init__(self, dialog: Any) -> None:
        super().__init__(dialog)
        self.dialog, self.ctx = dialog, dialog.ctx
        self._overview: Dict[str, Any] = {}
        self._shown = self._select_next = ""
        self._filling = False
        self._build()

    # -------------------------------------------------------------- building
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self._list_side(splitter))
        splitter.addWidget(self._form_side(splitter))
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        layout.addWidget(splitter)
        for identity, label, slot in (("new_profile", "New profile", self.new_profile),
                                      ("export_profile", "Export profile", self.export_profile),
                                      ("import_profile", "Import profiles", self.import_profiles)):
            bind_artifact_action(self.ctx, self, f"methodology.{identity}", label, slot, "toolbar:methodology", None)

    def _button(self, text: str, slot, tip: str, parent: QWidget) -> QPushButton:
        button = QPushButton(text, parent)
        button.setToolTip(tip)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def _list_side(self, parent: QWidget) -> QWidget:
        side = QWidget(parent)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget(side)
        self.list.setAccessibleName("Methodology profiles")
        self.list.currentItemChanged.connect(lambda *_: self._show_profile())
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)       # long names are elided
        layout.addWidget(self.list, 1)
        self.new = self._button("New…", self.new_profile, "Make an empty profile.", side)
        self.copy = self._button("Duplicate", self._duplicate, "Copy this profile with its documents and settings.", side)
        self.remove = self._button("Delete…", self._delete, "Delete this profile. Its documents stay in the library.", side)
        self.export = self._button("Export…", self.export_profile, "Save this profile as a Papyrus pack.", side)
        self.bring = self._button("Import…", self.import_profiles, "Bring in profiles from a Papyrus pack.", side)
        for pair in ((self.new, self.copy), (self.export, self.bring), (self.remove,)):
            row = QHBoxLayout()
            for button in pair:
                row.addWidget(button)
            layout.addLayout(row)
        return side

    def _form_side(self, parent: QWidget) -> QWidget:
        area = QScrollArea(parent)
        area.setWidgetResizable(True)
        side = QWidget(area)
        layout = QVBoxLayout(side)
        form = QFormLayout()
        self.name, self.discipline = QLineEdit(side), QLineEdit(side)
        self.description, self.guidance = QPlainTextEdit(side), QPlainTextEdit(side)
        self.discipline.setPlaceholderText("Optional, e.g. History, Nursing, Law")
        self.guidance.setPlaceholderText(GUIDANCE_HINT)
        for field in (self.description, self.guidance):
            field.setFixedHeight(64)
            field.setTabChangesFocus(True)
        for label, field in (("Name", self.name), ("Discipline", self.discipline), ("Description", self.description),
                             ("Your guidance", self.guidance)):
            form.addRow(label, field)
            field.textChanged.connect(self._typed)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.state = QLabel(side)
        self.state.setWordWrap(True)
        self.save = self._button("Save changes", self._save, "Save the name, description and guidance.", side)
        row.addWidget(self.state, 1)
        row.addWidget(self.save)
        layout.addLayout(row)
        self.sources = QTreeWidget(side)
        self.sources.setHeaderLabels(["Use", "Document", "Priority", "Status"])
        self.sources.setRootIsDecorated(False)
        self.sources.setAccessibleName("Documents in this profile")
        self.sources.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.sources.header().setStretchLastSection(False)
        self.sources.itemChanged.connect(self._toggled)
        self.sources.itemSelectionChanged.connect(self._enable)
        self.sources.setMinimumHeight(110)
        layout.addWidget(self.sources, 1)
        row = QHBoxLayout()
        self.add = self._button("Add document", lambda: None, "Use a library document in this profile.", side)
        self.menu = QMenu(self.add)
        self.add.setMenu(self.menu)
        self.take_out = self._button("Take out", self._take_out, "Remove the selected document from this profile only. It "
                                     "stays in the library and in other profiles.", side)
        self.for_project = self._button("Use for this project", self._use_for_project,
                                        "Brainstorm in the open project uses this profile.", side)
        self.as_default = self._button("Make default", self._make_default,
                                       "Projects without their own choice use this profile.", side)
        for widget in (self.add, self.take_out, self.for_project, self.as_default):
            row.addWidget(widget)
        layout.addLayout(row)
        area.setWidget(side)
        return area

    # ---------------------------------------------------------------- showing
    def show_overview(self, overview: Dict[str, Any]) -> None:
        self._overview = overview
        wanted = self._select_next or self._shown or overview.get("choices", {}).get("profile_id", "")
        self._select_next = ""
        project = overview.get("choices", {}).get("profile_id", "")
        self.list.blockSignals(True)
        self.list.clear()
        for profile in overview.get("profiles") or []:
            marks = [m for m, on in (("default", profile["is_default"]), ("this project", profile["id"] == project)) if on]
            item = QListWidgetItem(profile["name"] + (f"  ({', '.join(marks)})" if marks else ""))
            item.setData(ROLE, profile)
            item.setToolTip(item.text())
            self.list.addItem(item)
        self.list.blockSignals(False)
        self.select(wanted)

    def select(self, profile_id: str) -> None:
        rows = [self.list.item(i).data(ROLE)["id"] for i in range(self.list.count())]
        if rows:
            self.list.setCurrentRow(rows.index(profile_id) if profile_id in rows else max(0, self.list.currentRow()))
        self._show_profile()

    def current(self) -> Optional[Dict[str, Any]]:
        item = self.list.currentItem()
        return item.data(ROLE) if item else None

    def _show_profile(self) -> None:
        profile = self.current()
        if profile is None:
            return
        unsaved = self.save.isEnabled() and self._shown == profile["id"]       # a reload must not erase typing
        self._filling = True
        try:
            if not unsaved:
                self.name.setText(profile["name"])
                self.discipline.setText(profile["discipline"])
                self.description.setPlainText(profile["description"])
                self.guidance.setPlainText(profile["guidance"])
                self.save.setEnabled(False)
            self.name.setReadOnly(profile["protected"])
            self.name.setToolTip("The included profile keeps its name. Duplicate it to make your own version."
                                 if profile["protected"] else "")
            self._show_sources(profile)
        finally:
            self._filling = False
        self._shown = profile["id"]
        self.state.setText("" if profile["usable"] else "Add at least one indexed document to use this profile.")
        self._fill_menu(profile)
        self._enable()

    def _show_sources(self, profile: Dict[str, Any]) -> None:
        self.sources.clear()
        for link in profile["sources"]:
            item = QTreeWidgetItem(["", link["title"], "", STATUS.get(link["status"], link["status"])])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked if link["enabled"] else Qt.CheckState.Unchecked)
            item.setData(0, ROLE, link["source_id"])
            item.setToolTip(1, link["title"])
            self.sources.addTopLevelItem(item)
            combo = QComboBox(self.sources)
            combo.setAccessibleName(f"Priority of {link['title']}")
            combo.setToolTip("Higher priority documents come first when passages are about equally relevant.")
            for value, label in PRIORITIES:
                combo.addItem(label, value)
            combo.setCurrentIndex(combo.findData(link["priority"]))
            combo.activated.connect(lambda _i, box=combo, source=link["source_id"]: self._edit(
                "set_source", source_id=source, priority=box.currentData()))
            self.sources.setItemWidget(item, 2, combo)
        for column in (0, 2, 3):
            self.sources.resizeColumnToContents(column)

    def _fill_menu(self, profile: Dict[str, Any]) -> None:
        self.menu.clear()
        used = {link["source_id"] for link in profile["sources"]}
        for document in self._overview.get("documents") or []:
            if document["id"] not in used:
                self.menu.addAction(document["title"], lambda source=document["id"]: self._edit("add_source", source_id=source))
        self.menu.addSeparator()
        self.menu.addAction("Import new documents…", self._import_documents)

    def _enable(self) -> None:
        profile = self.current() or {}
        self.remove.setEnabled(bool(profile) and not profile.get("protected"))
        self.take_out.setEnabled(bool(self.sources.selectedItems()))
        self.as_default.setEnabled(bool(profile) and not profile.get("is_default"))
        manager = getattr(self.ctx, "project_manager", None)
        project = bool(getattr(manager, "project_filepath", None))
        self.for_project.setEnabled(project and profile.get("id") != self._overview.get("choices", {}).get("profile_id"))

    # --------------------------------------------------------------- changes
    def _edit(self, action: str, **arguments: Any) -> None:
        self.dialog.edits.submit(action, profile_id=self.current()["id"], **arguments)

    def edited(self, action: str, result: Any) -> None:
        if action in {"create", "duplicate"} and result:
            self._select_next = result["id"]
        if action == "update":
            self.save.setEnabled(False)
            self.dialog.say("Saved.")

    def _typed(self, *_args) -> None:
        if not self._filling:
            self.save.setEnabled(bool(self.name.text().strip()))

    def _save(self) -> None:
        fields = {"discipline": self.discipline.text(), "description": self.description.toPlainText(),
                  "guidance": self.guidance.toPlainText()}
        if not self.current()["protected"]:
            fields["name"] = self.name.text()
        self._edit("update", **fields)

    def _toggled(self, item: QTreeWidgetItem, column: int) -> None:
        if not self._filling and column == 0:
            self._edit("set_source", source_id=item.data(0, ROLE), enabled=item.checkState(0) == Qt.CheckState.Checked)

    def new_profile(self) -> None:
        name, ok = QInputDialog.getText(self, "New profile", "Name")
        if ok and name.strip():
            self.dialog.edits.submit("create", name=name.strip())

    def _duplicate(self) -> None:
        self._edit("duplicate")

    def _delete(self) -> None:
        profile = self.current()
        answer = QMessageBox.question(self, "Delete profile", f"Delete “{profile['name']}”?\n\nIts documents stay in the "
                                      "library. Projects that use it will use the default profile.")
        if answer == QMessageBox.StandardButton.Yes:
            self._edit("delete")

    def _take_out(self) -> None:
        for item in self.sources.selectedItems():
            self._edit("remove_source", source_id=item.data(0, ROLE))

    def _use_for_project(self) -> None:
        self.dialog.edits.submit("project_choice", name="profile_id", value=self.current()["id"])

    def _make_default(self) -> None:
        self._edit("set_default")

    def _import_documents(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Add documents to this profile", "",
                                                file_filter(self._overview.get("extensions") or []))
        if paths:
            self.dialog.service.tasks.import_files(paths, self.current()["id"])

    def export_profile(self) -> None:
        profile = self.current()
        if profile:
            self.dialog.say(pack_actions.export_profiles(self.ctx, [profile["id"]], profile["name"], self))

    def import_profiles(self) -> None:
        self.dialog.say(pack_actions.import_profiles(self.ctx, self))
        self.dialog.reload()


__all__ = ["ProfilesTab"]
