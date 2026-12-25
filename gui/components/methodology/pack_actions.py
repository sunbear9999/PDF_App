"""Sharing methodology profiles as .ppack: which files go in, and who may share them."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget)

from core.services.methodology.pack import PACK_CATEGORY
from gui.components.methodology.commands import service_of
from gui.managers.dialog_manager import exec_as_modal

ROLE = Qt.ItemDataRole.UserRole
FILTER = "Papyrus Pack (*.ppack)"


class RightsDialog(QDialog):
    """Says what is shared as a file, and lets the user add files they have the right to share."""

    def __init__(self, plan: List[Dict[str, Any]], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Documents in this pack")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        included = [d["title"] for d in plan if d["state"] == "shareable"]
        details_only = [d["title"] for d in plan if d["state"] in {"no_file", "too_large"}]
        for text, titles in (("Included as files (openly licensed books that come with Papyrus):", included),
                             ("Shared as details only (no file here, or larger than 60 MB):", details_only)):
            if titles:
                layout.addWidget(self._text(text + "\n" + "\n".join(f"• {t}" for t in titles)))
        layout.addWidget(self._text("Your own documents are shared as details only: title, authors, licence and a fingerprint "
                                    "of the file. Whoever imports the pack attaches their own copy.\n\nTick a document to "
                                    "put its file in the pack:"))
        self.list = QListWidget(self)
        self.list.setAccessibleName("Your documents")
        for document in plan:
            if document["state"] == "needs_rights":
                licence = document["licence"] or "licence not recorded"
                item = QListWidgetItem(f"{document['title']} ({licence}, {document['size'] / 1_048_576:.1f} MB)")
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                item.setData(ROLE, document["id"])
                self.list.addItem(item)
        layout.addWidget(self.list)
        self.confirm = QCheckBox("I have the right to share the ticked files with everyone who gets this pack.", self)
        layout.addWidget(self.confirm)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Continue")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.list.itemChanged.connect(self._check)
        self.confirm.toggled.connect(self._check)
        self._check()

    def _text(self, text: str) -> QLabel:
        label = QLabel(self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(text)
        label.setWordWrap(True)
        return label

    def _check(self, *_args) -> None:
        ticked = bool(self.ticked())
        self.confirm.setEnabled(ticked)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(not ticked or self.confirm.isChecked())

    def ticked(self) -> List[str]:
        items = [self.list.item(i) for i in range(self.list.count())]
        return [item.data(ROLE) for item in items if item.checkState() == Qt.CheckState.Checked]


def confirm_documents(app_context: Any, profile_ids: List[str], parent: Optional[QWidget] = None) -> bool:
    """Ask about the user's own files before an export. False when the user cancels."""
    service = service_of(app_context)
    if service is None:
        return True
    service.pack_handler()
    plan = service.pack.export_plan(profile_ids)
    if not any(d["state"] == "needs_rights" for d in plan):
        service.pack.confirm_rights([])
        return True
    dialog = RightsDialog(plan, parent)
    if exec_as_modal(dialog) != QDialog.DialogCode.Accepted:
        return False
    service.pack.confirm_rights(dialog.ticked())
    return True


def export_profiles(app_context: Any, profile_ids: List[str], name: str, parent: QWidget) -> str:
    """Export as a pack of its own. Returns a line for the status bar."""
    if not confirm_documents(app_context, profile_ids, parent):
        return "Export cancelled."
    safe = "".join(c if c.isalnum() or c in " -_" else "-" for c in name).strip() or "profile"
    path, _ = QFileDialog.getSaveFileName(parent, "Export methodology profile", f"{safe}.ppack", FILTER)
    if not path:
        return "Export cancelled."
    path = path if path.endswith(".ppack") else path + ".ppack"
    outcome = _Outcome(app_context.pack_service)
    app_context.pack_service.export_pack(path, {PACK_CATEGORY: list(profile_ids)}, name, "Methodology profile")
    return outcome.finish() or f"Saved {path}"


def import_profiles(app_context: Any, parent: QWidget) -> str:
    path, _ = QFileDialog.getOpenFileName(parent, "Import methodology profiles", "", FILTER)
    if not path:
        return "Import cancelled."
    packs = app_context.pack_service
    outcome = _Outcome(packs)
    _manifest, categories = packs.preview_pack(path)
    items = categories.get(PACK_CATEGORY) or []
    if not items:
        return outcome.finish() or "This pack holds no methodology profiles."
    selection, renames = {PACK_CATEGORY: [item.item_id for item in items]}, {}
    conflicts = packs.find_import_conflicts({PACK_CATEGORY: items}, selection)
    if conflicts:
        from gui.components.dialogs.import_export_tab import _ConflictDialog
        themes = getattr(app_context, "theme_manager", None)
        dialog = _ConflictDialog(conflicts, themes.get_theme() if themes else {}, parent)
        if exec_as_modal(dialog) != QDialog.DialogCode.Accepted:
            outcome.finish()
            return "Import cancelled."
        renames, skipped = dialog.get_resolution()
        selection[PACK_CATEGORY] = [i for i in selection[PACK_CATEGORY] if i not in skipped]
        if not selection[PACK_CATEGORY]:
            outcome.finish()
            return "Nothing was imported."
    summary = packs.import_pack(path, selection, renames)
    return outcome.finish() or f"Imported {summary.get(PACK_CATEGORY, 0)} profile(s)."


class _Outcome:
    """Collects PackService's failure message during one call."""

    def __init__(self, packs: Any) -> None:
        self._packs, self._error = packs, ""
        packs.operation_failed.connect(self._failed)

    def _failed(self, message: str) -> None:
        self._error = message

    def finish(self) -> str:
        self._packs.operation_failed.disconnect(self._failed)
        return self._error


__all__ = ["RightsDialog", "confirm_documents", "export_profiles", "import_profiles"]
