"""Edit the other wordings that mean one entity ("sickness" for "disease")."""
from __future__ import annotations

from typing import Callable, Dict, List

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout

EXPLANATION = ("One alias per line. Every place an alias is written, in every source, becomes a mention of "
               "this entity. Sources that contain the name or an alias are reprocessed (local only). "
               "Remove a line to undo it.")


class EntityAliasesDialog(QDialog):
    """Modeless; ``on_save(aliases)`` runs when the user confirms."""

    def __init__(self, info: Dict, on_save: Callable[[List[str]], None], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Aliases of “{info.get('name', '')}”")
        self._on_save = on_save
        layout = QVBoxLayout(self)
        heading = QLabel(f"<b>{_escape(info.get('name', ''))}</b> · {_escape(info.get('type_label', ''))}", self)
        layout.addWidget(heading)
        self.editor = QPlainTextEdit("\n".join(info.get("aliases") or []), self)
        self.editor.setAccessibleName("Aliases, one per line")
        self.editor.setPlaceholderText("sickness\nillness")
        layout.addWidget(self.editor)
        found = info.get("found_aliases") or []
        if found:
            known = QLabel("Already found as this entity: " + ", ".join(found), self)
            known.setWordWrap(True)
            layout.addWidget(known)
        note = QLabel(EXPLANATION, self)
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def aliases(self) -> List[str]:
        return [" ".join(line.split()) for line in self.editor.toPlainText().splitlines() if line.strip()]

    def _save(self) -> None:
        self._on_save(self.aliases())
        self.accept()


def _escape(text: str) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
