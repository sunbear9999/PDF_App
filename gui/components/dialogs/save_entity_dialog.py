"""Name and type a selected passage before saving it as an entity."""
from __future__ import annotations

from typing import Callable, Dict, List

from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout

EXPLANATION = ("Papyrus will treat every occurrence of this name, in every source, as this entity with this type. "
               "Sources that contain it are reprocessed (Entities and Entity linking, local only). "
               "You can undo it later from the same menu.")
DEFAULT_TYPE = "UNKNOWN"


class SaveEntityDialog(QDialog):
    """Modeless; ``on_save(name, entity_type)`` runs when the user confirms."""

    def __init__(self, name: str, types: List[Dict[str, str]], on_save: Callable[[str, str], None],
                 parent=None, suggested_type: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle("Save as entity")
        self._on_save = on_save
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(name, self)
        self.name_edit.setAccessibleName("Entity name")
        self.name_edit.setToolTip("The name as it is written in the source. Edit it to drop extra words.")
        form.addRow("Name:", self.name_edit)
        self.type_combo = QComboBox(self)
        self.type_combo.setAccessibleName("Entity type")
        for item in types:
            self.type_combo.addItem(item["label"], item["id"])
        index = self.type_combo.findData(suggested_type or DEFAULT_TYPE)
        self.type_combo.setCurrentIndex(max(index, 0))
        form.addRow("Type:", self.type_combo)
        layout.addLayout(form)
        note = QLabel(EXPLANATION, self)
        note.setWordWrap(True)
        layout.addWidget(note)
        self.problem = QLabel("", self)
        self.problem.setWordWrap(True)
        self.problem.hide()
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save(self) -> None:
        name = " ".join(self.name_edit.text().split())
        if sum(c.isalpha() for c in name) < 2:
            self.problem.setText("A name needs at least two letters.")
            self.problem.show()
            return
        self._on_save(name, self.type_combo.currentData())
        self.accept()
