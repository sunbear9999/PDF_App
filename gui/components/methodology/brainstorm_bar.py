"""Brainstorm's methodology controls: guidance on or off, which profile, and project evidence.

Choices are kept with the project. Picking a profile here applies to this conversation; the
menu makes it the project's choice or the app default.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QMenu, QToolButton, QWidget

from core.registries import release_availability as release
from gui.components.artifact_actions import bind_artifact_action
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.components.methodology.commands import SERVICE, EditQueue, open_library, service_of

STRICT_TIP = "Strict mode answers only from your project's documents, so methods guidance is off."


class MethodologyBar(QWidget):
    changed = Signal()

    def __init__(self, app_context: Any, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.ctx, self.service = app_context, service_of(app_context)
        self._choices: Dict[str, str] = {}
        self._conversation_profile = ""
        self._strict = self._needs_evidence = False
        self._build()
        self.runner = ArtifactTaskRunner(app_context, self, service_name=SERVICE)
        self.runner.completed.connect(lambda _operation: self._apply(self.runner.result or {}))
        self.edits = EditQueue(app_context, self)
        self.setVisible(self.service is not None)
        if self.service is not None:
            self.service.tasks.jobs.changed.connect(self.reload)
            bus = getattr(app_context, "bus", None)
            if bus is not None and hasattr(bus, "project_loaded"):
                bus.project_loaded.connect(self._project_changed)
            self.reload()

    def _build(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 4)
        self.grounding = QCheckBox(release.label(release.METHODS_GUIDANCE, "Methods guidance"), self)
        self.profile = QComboBox(self)
        self.profile.setMinimumWidth(110)
        self.profile.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.profile.setAccessibleName("Methodology profile")
        self.profile.setToolTip("The methodology profile used in this conversation.")
        self.more = QToolButton(self)
        self.more.setText("Library")
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more.setToolTip("Open the Methodology Library or save this profile choice.")
        menu = QMenu(self.more)
        menu.addAction("Open Methodology Library…", lambda: open_library(self.ctx, self.window()))
        menu.addSeparator()
        self.act_project = menu.addAction("Use this profile for the project", self._save_for_project)
        self.act_default = menu.addAction("Make this profile the default for all projects", self._save_as_default)
        self.more.setMenu(menu)
        self.evidence = QCheckBox("Project evidence", self)
        for widget, stretch in ((self.grounding, 0), (self.profile, 1), (self.more, 0), (self.evidence, 0)):
            layout.addWidget(widget, stretch)
        self.grounding.clicked.connect(lambda on: self._save_choice("grounding", on))
        self.evidence.clicked.connect(lambda on: self._save_choice("project_evidence", on))
        self.profile.activated.connect(self._profile_picked)
        bind_artifact_action(self.ctx, self, "methodology.toggle_grounding", "Methods guidance", self.toggle_grounding,
                             "toolbar:brainstorm", None)
        bind_artifact_action(self.ctx, self, "methodology.toggle_evidence", "Project evidence", self.toggle_evidence,
                             "toolbar:brainstorm", None)
        from gui.managers.methodology_key_specs import TIPS
        self.grounding.setToolTip(TIPS["methodology.toggle_grounding"])
        self.evidence.setToolTip(TIPS["methodology.toggle_evidence"])

    # --------------------------------------------------------------- state
    def grounded(self) -> bool:
        return self.service is not None and self.grounding.isEnabled() and self.grounding.isChecked()

    def pipeline_state(self) -> Dict[str, Any]:
        return {"methodology_profile_id": self._conversation_profile,
                "include_project_evidence": self.evidence.isChecked()}

    def set_mode(self, strict: bool, needs_evidence: bool) -> None:
        """Brainstorm's strategy mode: strict evidence excludes guidance; RAG modes require evidence."""
        self._strict, self._needs_evidence = strict, needs_evidence
        self._refresh()

    def reload(self, *_args) -> None:
        self.runner.start("bar_state")

    def _project_changed(self, *_args) -> None:
        self._conversation_profile = ""
        self.reload()

    def _apply(self, state: Dict[str, Any]) -> None:
        self._choices = state.get("choices") or {}
        profiles = state.get("profiles") or []
        ids = {p["id"] for p in profiles}
        if self._conversation_profile not in ids:
            self._conversation_profile = ""
        current = self._conversation_profile or (
            self._choices.get("profile_id") if self._choices.get("profile_id") in ids else state.get("default_id", ""))
        self.profile.clear()
        for profile in profiles:
            self.profile.addItem(profile["name"] if profile["usable"] else f"{profile['name']} (no usable documents)",
                                 profile)
            self.profile.setItemData(self.profile.count() - 1, profile["description"], 3)       # tooltip
        self.profile.setCurrentIndex(max(0, next((i for i, p in enumerate(profiles) if p["id"] == current), 0)))
        self._refresh()

    def _refresh(self) -> None:
        profile = self.profile.currentData() or {}
        usable = bool(profile.get("usable"))
        self.grounding.setEnabled(usable and not self._strict)
        self.grounding.setChecked(usable and not self._strict and self._choices.get("grounding") != "off")
        from gui.managers.methodology_key_specs import TIPS
        self.grounding.setToolTip(STRICT_TIP if self._strict else TIPS["methodology.toggle_grounding"] if usable else
                                  "This profile has no indexed documents yet. Open the library to add some.")
        self.profile.setEnabled(not self._strict)
        on = self.grounding.isChecked()
        self.evidence.setEnabled(on and not self._needs_evidence)
        self.evidence.setChecked(self._needs_evidence or self._choices.get("project_evidence") == "on")
        self.act_project.setEnabled(bool(profile) and profile.get("id") != self._choices.get("profile_id"))
        self.act_default.setEnabled(bool(profile) and not profile.get("is_default"))
        self.changed.emit()

    # ------------------------------------------------------------- choices
    def toggle_grounding(self) -> None:
        if self.grounding.isEnabled():
            self.grounding.click()

    def toggle_evidence(self) -> None:
        if self.evidence.isEnabled():
            self.evidence.click()

    def _save_choice(self, name: str, on: bool) -> None:
        self._choices[name] = "on" if on else "off"
        self.edits.submit("project_choice", name=name, value=self._choices[name])
        self._refresh()

    def _profile_picked(self, *_args) -> None:
        self._conversation_profile = (self.profile.currentData() or {}).get("id", "")
        self._refresh()

    def _save_for_project(self) -> None:
        self._choices["profile_id"] = (self.profile.currentData() or {}).get("id", "")
        self.edits.submit("project_choice", name="profile_id", value=self._choices["profile_id"])
        self._refresh()

    def _save_as_default(self) -> None:
        self.edits.submit("set_default", profile_id=(self.profile.currentData() or {}).get("id", ""))

    def update_theme(self, theme: Dict[str, Any]) -> None:
        text, border = theme.get("text_main", "#fff"), theme.get("border", "#444")
        self.setStyleSheet(
            f"QCheckBox {{ color: {text}; }} QCheckBox:disabled {{ color: {theme.get('text_muted', '#888')}; }}"
            f"QComboBox, QToolButton {{ background: {theme.get('bg_input', '#2b2b2b')}; color: {text}; "
            f"border: 1px solid {border}; border-radius: 4px; padding: 3px 6px; }}"
            f"QToolButton::menu-indicator {{ image: none; }}")


__all__ = ["MethodologyBar"]
