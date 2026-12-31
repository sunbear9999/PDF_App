"""“What do you want Papyrus to do?”: the first thing AI Setup shows."""
from __future__ import annotations

import shutil
from typing import Dict, List

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QToolButton, QVBoxLayout, QWidget

from core.events.domains.help_events import HelpIntent, HelpPayload
from core.models.capability_models import SetupFacts
from core.services.system import setup_items
from core.services.system.setup_installer import SetupInstaller
from core.services.system.setup_items import SetupGoal, SetupItem, size_text
from gui.components.ai_setup.item_card import SetupItemCard
from gui.components.settings_styles import btn_primary, label_style, theme_value
from gui.theme.live_style import hold_theme, themed_style

HIGHLIGHT_MS = 4000


class GoalSection(QFrame):
    """One goal: closed it is a title, a sentence and its state; open it shows its items."""
    install_requested = Signal(list)

    def __init__(self, goal: SetupGoal, theme: dict, parent=None) -> None:
        super().__init__(parent)
        self.goal, self.cards = goal, []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 8)
        layout.setSpacing(6)
        top = QHBoxLayout()
        self.toggle = QToolButton()
        self.toggle.setText(goal.title)
        self.toggle.setCheckable(bool(goal.items))
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        themed_style(self.toggle, lambda t: (
            f"QToolButton {{ color: {theme_value(t, 'text_main')}; background: transparent; "
                                  "border: none; font-size: 14px; font-weight: 700; padding: 4px 2px; }"), theme)
        self.toggle.toggled.connect(self._open)
        self.state = QLabel()
        themed_style(self.state, lambda t: label_style(t, muted=True, size=12), theme)
        self.state.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.toggle)
        top.addWidget(self.state, 1)
        layout.addLayout(top)
        summary = QLabel(goal.summary)
        summary.setWordWrap(True)
        themed_style(summary, lambda t: label_style(t, muted=True, size=12), theme)
        layout.addWidget(summary)
        self.install_all = QPushButton()
        themed_style(self.install_all, btn_primary, theme)
        self.install_all.clicked.connect(lambda: self.install_requested.emit(list(self._needed)))
        layout.addWidget(self.install_all, 0, Qt.AlignmentFlag.AlignLeft)
        self.body = QWidget(self)
        body = QVBoxLayout(self.body)
        body.setContentsMargins(12, 2, 0, 0)
        body.setSpacing(8)
        for item in goal.items:
            body.addWidget(self._card(item, theme))
        if goal.extras:
            also = QLabel("Also useful")
            themed_style(also, lambda t: label_style(t, muted=True, size=12) + " font-weight: 700;", theme)
            body.addWidget(also)
            for item in goal.extras:
                body.addWidget(self._card(item, theme))
        layout.addWidget(self.body)
        self._needed: List[SetupItem] = []
        self._open(False)

    def _card(self, item: SetupItem, theme: dict) -> SetupItemCard:
        card = SetupItemCard(item, theme, self.body)
        self.cards.append(card)
        return card

    def _open(self, on: bool) -> None:
        self.toggle.setArrowType(Qt.ArrowType.NoArrow if not self.goal.items else
                                 Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.body.setVisible(on and bool(self.goal.items))

    def show_state(self, facts: SetupFacts, installer: SetupInstaller) -> None:
        busy = False
        for card in self.cards:
            job = installer.job(card.item)
            busy = busy or (job is not None and job.active)
            card.show_state(facts, job)
        self._needed = setup_items.still_needed(self.goal, facts) if facts.known else []
        total = sum(item.download_bytes for item in self._needed)
        self.install_all.setVisible(bool(self._needed) and not self.goal.each_on_its_own and not busy)
        self.install_all.setText(f"Install what is missing ({size_text(total)})…")
        self.state.setText(self._summary(facts, busy))

    def _summary(self, facts: SetupFacts, busy: bool) -> str:
        if not self.goal.items:
            return "Ready"
        if not facts.known:
            return "Checking…"
        if busy:
            return "Installing…"
        if self.goal.each_on_its_own:
            return f"{len(self.goal.items) - len(self._needed)} of {len(self.goal.items)} installed"
        return "Installed" if not self._needed else "Not installed"


class GoalsPage(QWidget):
    def __init__(self, app_context, theme: dict, parent=None) -> None:
        super().__init__(parent)
        self._ctx, self._theme = app_context, theme
        hold_theme(self, "_theme")
        self._service = app_context.capability_service
        self.installer = SetupInstaller(app_context.bus, app_context.install_manager, app_context.model_install_service)
        self.sections: Dict[str, GoalSection] = {}
        self._goals: List[SetupGoal] = []
        self.shown_card = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(4)
        title = QLabel("What do you want Papyrus to do?")
        themed_style(title, lambda t: label_style(t, size=16) + " font-weight: 700;", theme)
        intro = QLabel("Everything runs on this computer. Nothing is downloaded until you press Install, and you can "
                       "come back and change your mind at any time.")
        intro.setWordWrap(True)
        themed_style(intro, lambda t: label_style(t, muted=True, size=12), theme)
        self._layout.addWidget(title)
        self._layout.addWidget(intro)
        self._service.changed.connect(self.refresh)
        if app_context.install_manager is not None:
            app_context.install_manager.changed.connect(self._job_changed)
        self.refresh()

    # ------------------------------------------------------------- showing

    def refresh(self) -> None:
        facts = self._service.facts
        goals = setup_items.build_goals(facts, self._backends(), _voice())
        if goals != self._goals:                # another backend is in use now, so other models fit
            self._rebuild(goals)
        for section in self.sections.values():
            section.show_state(facts, self.installer)

    def _job_changed(self, _key: str) -> None:
        for section in self.sections.values():
            section.show_state(self._service.facts, self.installer)

    def _backends(self) -> dict:
        registry = getattr(self._ctx, "llm_backend_registry", None)
        return {spec.id: spec for spec in registry.get_all()} if registry else {}

    def _rebuild(self, goals: List[SetupGoal]) -> None:
        opened = {key for key, section in self.sections.items() if section.toggle.isChecked()}
        for section in self.sections.values():
            self._layout.removeWidget(section)
            section.hide()
            section.deleteLater()
        self._goals, self.sections = goals, {}
        for goal in goals:
            section = GoalSection(goal, self._theme, self)
            section.install_requested.connect(self.install)
            for card in section.cards:
                card.install_requested.connect(lambda item: self.install([item]))
                card.cancel_requested.connect(self.installer.cancel)
                card.remove_requested.connect(self._remove)
                card.switch_on_requested.connect(self._switch_on)
                card.help_requested.connect(self._help)
            self.sections[goal.id] = section
            self._layout.addWidget(section)
            section.toggle.setChecked(goal.id in opened)

    def show_item(self, target: str) -> bool:
        """Open the goal that holds ``target`` and point at its card."""
        for section in self.sections.values():
            for card in section.cards:
                if card.item.target == target or (target.endswith(":") and card.item.target.startswith(target)):
                    section.toggle.setChecked(True)
                    card.highlight()
                    QTimer.singleShot(HIGHLIGHT_MS, card, lambda c=card: c.highlight(False))
                    self.shown_card = card
                    return True
        return False

    # ------------------------------------------------------------- doing

    def install(self, items: List[SetupItem]) -> None:
        items = self._with_program(items)
        if len(items) == 1 or self._confirmed(items):
            self.installer.install(items)

    def _with_program(self, items: List[SetupItem]) -> List[SetupItem]:
        """A model needs the program that runs it."""
        if not any(item.kind == "model" for item in items) or any(item.kind == "backend" for item in items):
            return items
        program = next((item for goal in self._goals for item in goal.items if item.kind == "backend"), None)
        if program is None or setup_items.installed(program, self._service.facts):
            return items
        return [program, *items]

    def _confirmed(self, items: List[SetupItem]) -> bool:
        total = sum(item.download_bytes for item in items)
        lines = [f"• {item.name}: {size_text(item.download_bytes) or 'size shown when it starts'}" for item in items]
        free = shutil.disk_usage(self._ctx.core.user_data_dir).free
        text = "Papyrus will download and install:\n\n" + "\n".join(lines) + \
               f"\n\nTotal download: about {size_text(total)}. Free space on this disk: {size_text(free)}.\n" \
               "You can cancel at any time."
        return QMessageBox.question(self, "Install", text, QMessageBox.StandardButton.Ok |
                                    QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Ok

    def _remove(self, item: SetupItem) -> None:
        text = f"Remove {item.name} from this computer? What it already produced stays. You can install it again later."
        if QMessageBox.question(self, "Remove", text) != QMessageBox.StandardButton.Yes:
            return
        if error := self.installer.remove(item):
            QMessageBox.warning(self, "Not removed", error)

    def _switch_on(self, item: SetupItem) -> None:
        from gui.components.artifact_tasks import ArtifactTaskRunner
        if getattr(self, "_settings", None) is None:
            self._settings = ArtifactTaskRunner(self._ctx, self, service_name="model_readiness_service")
            self._settings.completed.connect(self._switched)
            self._settings.failed.connect(lambda error: QMessageBox.warning(self, "Not switched on", error))
            self.destroyed.connect(self._settings.shutdown)
        self._settings.start("set_resource_enabled", setting_key=item.setting_key, enabled=True)

    def _switched(self, _operation) -> None:
        self._settings.result = None
        self._service.refresh()

    def _help(self, topic_id: str) -> None:
        self._ctx.bus.help_action_requested.emit(HelpIntent.SHOW_TOPIC, HelpPayload(topic_id=topic_id))


def _voice():
    from core.backends.tts_backend import VOICE_CATALOG
    return next((voice for voice in VOICE_CATALOG if voice.recommended), VOICE_CATALOG[0] if VOICE_CATALOG else None)
