"""The list of guided walkthroughs: what each teaches, how long it takes, what it needs and how far you are."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from core.help.walkthrough_conditions import EXAMPLE_OPEN
from core.help.walkthrough_models import EXAMPLE_PROJECT, WalkthroughProgress, WalkthroughSpec
from gui.components.capability_gate import CapabilityNotice, capability_state
from gui.help.walkthrough_cards import tinted_box_css
from gui.icons import with_icon

LEVELS = {"beginner": "For beginners", "intermediate": "Some experience helps", "advanced": "Advanced"}


def facts_line(spec: WalkthroughSpec, progress: WalkthroughProgress, plugin_name: str = "") -> str:
    """"5 min · For beginners · Step 3 of 8"."""
    facts = [f"About {spec.minutes} min"] if spec.minutes else []
    facts.append(LEVELS.get(spec.level, spec.level.capitalize()))
    if spec.plugin_id:
        facts.append(f"From plugin {plugin_name or spec.plugin_id}")
    if progress.completed:
        facts.append("Finished")
    elif progress.started:
        facts.append(f"You are at step {max(0, spec.index_of(progress.step_id)) + 1} of {len(spec.steps)}")
    else:
        facts.append(f"{len(spec.steps)} step{'s' if len(spec.steps) != 1 else ''}")
    return " · ".join(facts)


def start_label(progress: WalkthroughProgress) -> str:
    return "Open again" if progress.completed else "Continue" if progress.started else "Start"


class WalkthroughCard(QFrame):
    chosen = Signal(str)

    def __init__(self, app_context, spec: WalkthroughSpec, progress: WalkthroughProgress, titles: dict[str, str],
                 parent: QWidget) -> None:
        super().__init__(parent)
        self.spec = spec
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(3)
        title = QLabel(f"<b>{spec.title}</b>", self)
        facts = QLabel(facts_line(spec, progress, _plugin_name(app_context, spec.plugin_id)), self)
        self.facts = with_icon(facts, "check") if progress.completed else facts
        lines = [title, facts]
        about = spec.outcome or spec.subtitle
        if about:
            lines.append(QLabel(about, self))
        first = [titles[key] for key in spec.prerequisites if key in titles]
        if first:
            lines.append(QLabel(f"Easier after: {', '.join(first)}", self))
        for line in lines:
            line.setWordWrap(True)
            layout.addWidget(line)
        self.notice = CapabilityNotice(app_context, self)
        layout.addWidget(self.notice)
        self.start = with_icon(QPushButton(start_label(progress), self), "play")
        self.start.setAccessibleName(f"{self.start.text()}: {spec.title}")
        self.start.clicked.connect(lambda: self.chosen.emit(self.spec.id))
        layout.addWidget(self.start, 0, Qt.AlignmentFlag.AlignLeft)
        self._gate(app_context, layout)
        self.setStyleSheet(tinted_box_css(self, self.palette().ColorRole.Mid))

    def _gate(self, app_context, layout: QVBoxLayout) -> None:
        """A walkthrough that cannot be done now cannot be started, and says why."""
        states = [capability_state(app_context, item) for item in self.spec.requires]
        missing = next((state for state in states if state is not None and not state.available), None)
        self.notice.show_state(missing)
        targets = getattr(getattr(app_context, "help_service", None), "ui_target_registry", None)
        no_example = self.spec.context == EXAMPLE_PROJECT and not (targets is not None and targets.is_met(EXAMPLE_OPEN))
        if no_example:
            note = QLabel("Works in the example project. Open it from Help → Welcome Center.", self)
            note.setWordWrap(True)
            layout.insertWidget(layout.count() - 1, note)
        self.start.setEnabled(missing is None and not no_example)


def _plugin_name(app_context, plugin_id: str) -> str:
    for plugin in getattr(getattr(app_context, "core", None), "_loaded_plugins", None) or []:
        plugin = plugin[0] if isinstance(plugin, tuple) else plugin
        if plugin_id and getattr(plugin, "plugin_id", "") == plugin_id:
            return getattr(plugin, "name", "") or plugin_id
    return plugin_id


class WalkthroughBrowser(QWidget):
    chosen = Signal(str)                    # walkthrough id

    def __init__(self, app_context, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._ctx = app_context
        self.cards: list[WalkthroughCard] = []
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)
        intro = QLabel("Learn by doing, in your own project. Papyrus shows where things are; you do each step.", self)
        intro.setWordWrap(True)
        root.addWidget(intro)
        row = QHBoxLayout()
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Find a walkthrough")
        self.search.setAccessibleName("Find a walkthrough")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh)
        row.addWidget(self.search)
        root.addLayout(row)
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        root.addWidget(self._scroll, 1)
        self._connect()
        self.refresh()

    def _connect(self) -> None:
        bus, service = getattr(self._ctx, "bus", None), getattr(self._ctx, "capability_service", None)
        for owner, name in ((service, "changed"), (bus, "plugin_loaded"), (bus, "plugin_unloaded"),
                            (getattr(self._ctx, "example_project_service", None), "changed")):
            signal = getattr(owner, name, None)
            if signal is not None:
                signal.connect(self._changed)

    def _changed(self, *_args) -> None:
        if self.isVisible():
            self.refresh()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh()

    def refresh(self, *_args) -> None:
        service = getattr(self._ctx, "help_service", None)
        registry, store = getattr(service, "walkthroughs", None), getattr(service, "progress_store", None)
        page = QWidget(self._scroll)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(6)
        self.cards = []
        if registry is not None:
            titles = {spec.id: spec.title for spec in registry.listed()}
            category = None
            for spec in registry.search(self.search.text()):
                if spec.category != category:
                    category = spec.category
                    heading = QLabel(f"<b>{category}</b>", page)
                    heading.setAccessibleName(category)
                    layout.addWidget(heading)
                progress = store.place_for(spec).load_walkthrough(spec) if store is not None else WalkthroughProgress()
                card = WalkthroughCard(self._ctx, spec, progress, titles, page)
                card.chosen.connect(self.chosen)
                layout.addWidget(card)
                self.cards.append(card)
            self._add_problems(registry, page, layout)
        if not self.cards:
            layout.insertWidget(0, QLabel("No walkthrough matches these words." if self.search.text()
                                          else "No walkthroughs are available.", page))
        layout.addStretch(1)
        position = self._scroll.verticalScrollBar().value()
        self._scroll.setWidget(page)                    # deletes the previous page
        self._scroll.verticalScrollBar().setValue(position)

    def _add_problems(self, registry, page: QWidget, layout: QVBoxLayout) -> None:
        """Say so when a plugin's walkthrough was left out; its author needs the reason."""
        self.problems = None
        if not registry.problems or self.search.text():
            return
        count = len(registry.problems)
        lines = [f"{problem.name}{f' (plugin {problem.plugin_id})' if problem.plugin_id else ''}: "
                 + " ".join(problem.errors[:3]) for problem in registry.problems]
        self.problems = QLabel(f"{count} walkthrough{'s' if count != 1 else ''} could not be loaded:\n" + "\n".join(lines),
                               page)
        self.problems.setTextFormat(Qt.TextFormat.PlainText)
        self.problems.setWordWrap(True)
        self.problems.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.problems)
