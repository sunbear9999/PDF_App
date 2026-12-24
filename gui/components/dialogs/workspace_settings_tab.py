"""Settings → Workspace: user-level workspace preferences (``WorkspacePreferences``).

Changes are saved at once and read the next time they are used (a new connection, a Find
Evidence search); the start-up options apply the next time a workspace view opens.
"""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QFormLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget

from core.services.knowledge.workspace_preferences import DEFAULTS, RANGES, WorkspacePreferences


class WorkspaceSettingsTab(QWidget):
    def __init__(self, app_context, parent=None):
        super().__init__(parent)
        prefs = getattr(app_context, "workspace_preferences", None)
        self.prefs = prefs if isinstance(prefs, WorkspacePreferences) else WorkspacePreferences()
        layout = QVBoxLayout(self)
        self.connection_details = QCheckBox("Open connection details when I make a connection", self)
        self.connection_details.setToolTip("After you pick a connection type, its window opens so you can set "
                                           "strength, confidence and a description. Off: the defaults are used and "
                                           "you can edit them later from the connection's right-click menu.")
        self.more_tools = QCheckBox("Start with the second toolbar row open", self)
        self.more_tools.setToolTip("Filters, colours, tidy, export, Inbox, sources, Connect, Health, Plan and ghost links.")
        layout.addWidget(self.connection_details)
        layout.addWidget(self.more_tools)
        form = QFormLayout()
        self.ghost = self._spin("ghost_threshold", "%")
        self.ghost.setToolTip("How similar two cards must be for a ghost link to appear (the slider starts here).")
        self.evidence = self._spin("find_evidence_results", " passages")
        self.evidence.setToolTip("How many passages 🔎 Find Evidence lists.")
        form.addRow("Ghost link similarity:", self.ghost)
        form.addRow("Find Evidence results:", self.evidence)
        layout.addLayout(form)
        note = QLabel("Workspace generative AI tools (Draft Outline, Find Weakpoints, Suggest Groups) use the "
                      "Main Answer model chosen in AI Setup; their prompts are in the Prompt Editor.", self)
        note.setWordWrap(True)
        layout.addWidget(note)
        reset = QPushButton("Restore defaults", self)
        reset.clicked.connect(self.reset)
        layout.addWidget(reset)
        layout.addStretch()
        self.refresh()
        self.connection_details.toggled.connect(lambda on: self.prefs.set("open_connection_details", on))
        self.more_tools.toggled.connect(lambda on: self.prefs.set("show_more_tools", on))
        self.ghost.valueChanged.connect(lambda v: self.prefs.set("ghost_threshold", v))
        self.evidence.valueChanged.connect(lambda v: self.prefs.set("find_evidence_results", v))

    def _spin(self, key, suffix):
        box = QSpinBox(self)
        box.setRange(*RANGES[key])
        box.setSuffix(suffix)
        return box

    def refresh(self) -> None:
        for widget, key in ((self.connection_details, "open_connection_details"), (self.more_tools, "show_more_tools"),
                            (self.ghost, "ghost_threshold"), (self.evidence, "find_evidence_results")):
            widget.blockSignals(True)
            if isinstance(DEFAULTS[key], bool):
                widget.setChecked(self.prefs.get(key))
            else:
                widget.setValue(self.prefs.get(key))
            widget.blockSignals(False)

    def reset(self) -> None:
        self.prefs.reset()
        self.refresh()
