"""Turns off what cannot run, says why in visible text, and links to the item in AI Setup.

    gate = CapabilityGate(app_context, "ai.chat", [self.btn_send], self)
    layout.addWidget(gate.notice)

Gate the button or menu entry that starts something, never the view: results made earlier stay
readable whatever is installed. While something is missing, the control stays off even if other code
switches it on (after a run, for example); that wish is kept and applied when it becomes possible.
"""
from __future__ import annotations

from typing import Callable, Iterable, Optional, Union

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from core.models.capability_models import CHECKING, CapabilityState
from gui.icons import with_icon

StateSource = Union[str, Callable[[], Optional[CapabilityState]]]


def open_ai_setup(app_context, target: str = "", parent: Optional[QWidget] = None):
    """Open Settings at AI Setup, at one item when ``target`` names it."""
    from gui.components.notification_wiring import open_settings
    return open_settings(app_context, parent, "ai_setup", target)


def capability_state(app_context, source: StateSource) -> Optional[CapabilityState]:
    """None when this window has no capability service (tests, small tools): nothing is gated then."""
    if callable(source):
        found = source()
    else:
        service = getattr(app_context, "capability_service", None)
        try:
            found = service.state(source) if service is not None else None
        except KeyError:                    # named by a plugin that is gone, or misspelled in one
            found = CapabilityState(source, "This", hidden=True)
    return found if isinstance(found, CapabilityState) else None


def follow_link(app_context, state: CapabilityState, parent: Optional[QWidget] = None) -> None:
    """AI Setup when Papyrus can install it, otherwise the help page that explains it."""
    if state.target or not state.help_topic:
        open_ai_setup(app_context, state.target, parent)
        return
    from core.events.domains.help_events import HelpIntent, HelpPayload
    app_context.bus.help_action_requested.emit(HelpIntent.SHOW_TOPIC, HelpPayload(topic_id=state.help_topic))


class CapabilityNotice(QWidget):
    """One line of text and a link. Takes no space while everything is there."""

    def __init__(self, app_context, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._ctx, self._state = app_context, None
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 2, 4, 2)
        row.setSpacing(6)
        self.icon = with_icon(QLabel(), "info")
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.link = QPushButton("Set up")
        self.link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.link.clicked.connect(self._follow)
        row.addWidget(self.icon)
        row.addWidget(self.text, 1)
        row.addWidget(self.link)
        self.hide()

    def show_state(self, state: Optional[CapabilityState], improvements: bool = False) -> None:
        self._state = state
        blocked = state is not None and not state.available
        better = improvements and not blocked and state is not None and bool(state.improvements)
        if blocked:
            self.text.setText(state.message)
            self.link.setVisible(bool(state.target or state.help_topic))
            self.link.setText("Set up in AI Setup" if state.target or not state.help_topic else "How to get it")
            self.setAccessibleName(state.message)
        elif better:
            self.text.setText(state.improvement_message)
            self.link.setVisible(True)
            self.link.setText("See options")
            self.setAccessibleName(state.improvement_message)
        self.setVisible((blocked or better) and self.parentWidget() is not None)

    def show_ready(self, text: str) -> None:
        """Nothing is missing, and the reader should know so: ``text``, and the way to change the models."""
        self._state = None
        self.text.setText(text)
        self.setAccessibleName(text)
        self.link.setText("Open AI Setup")
        self.link.setVisible(True)
        self.setVisible(self.parentWidget() is not None)

    def _follow(self) -> None:
        if self._state is None:
            open_ai_setup(self._ctx, "", self.window())
            return
        if self._state.available:
            open_ai_setup(self._ctx, self._state.improvement_target, self.window())
        else:
            follow_link(self._ctx, self._state, self.window())


class CapabilityGate(QObject):
    changed = Signal(bool)                      # available?

    def __init__(self, app_context, source: StateSource, controls: Iterable = (), parent: Optional[QWidget] = None,
                 *, on_change: Optional[Callable[[], None]] = None, improvements: bool = False) -> None:
        super().__init__(parent)
        self._improvements = improvements       # also say what would make the result better
        self._ctx, self._source, self._on_change = app_context, source, None
        self._controls, self._wanted, self._tips = [], {}, {}
        self._applying = False
        self.state: Optional[CapabilityState] = None
        self.notice = CapabilityNotice(app_context, parent)
        self._service = getattr(app_context, "capability_service", None)
        for control in controls:
            self.add(control)
        if hasattr(self._service, "changed") and hasattr(self._service.changed, "connect"):
            self._service.changed.connect(self.refresh)
        self.refresh()
        self._on_change = on_change             # from here on: the owner is still being built now

    @property
    def available(self) -> bool:
        return self.state is None or self.state.available

    def add(self, control) -> None:
        self._controls.append(control)
        self._wanted[id(control)] = _switched_on(control)
        self._tips[id(control)] = control.toolTip()
        if isinstance(control, QAction):
            control.enabledChanged.connect(lambda _on, c=control: self._switched(c))
        else:
            control.installEventFilter(self)
        if self.state is not None:
            self._apply_to(control)

    def set_source(self, source: StateSource) -> None:
        """Another blueprint was chosen, for example."""
        self._source = source
        self.refresh()

    def refresh(self) -> None:
        before = self.available
        self.state = capability_state(self._ctx, self._source)
        self._controls = [control for control in self._controls if shiboken6.isValid(control)]
        for control in self._controls:
            self._apply_to(control)
        if shiboken6.isValid(self.notice):
            self.notice.show_state(self.state, self._improvements)
        if before != self.available:
            if self._on_change is not None:
                self._on_change()
            self.changed.emit(self.available)

    def _apply_to(self, control) -> None:
        self._applying = True
        try:
            control.setEnabled(self.available and self._wanted[id(control)])
            control.setToolTip(self._tips[id(control)] if self.available else self.state.message)
        finally:
            self._applying = False

    def _switched(self, control) -> None:
        """Other code switched the control: keep the wish, but do not let it run."""
        if self._applying:
            return
        self._wanted[id(control)] = _switched_on(control)
        if self._wanted[id(control)] and not self.available:
            self._apply_to(control)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.EnabledChange and id(watched) in self._wanted:
            self._switched(watched)
        elif kind == QEvent.Type.Show and not self.available and hasattr(self._service, "refresh_if_old"):
            self._service.refresh_if_old()
        return False


def _switched_on(control) -> bool:
    """The control's own switch, also while the window or group around it is off."""
    return control.isEnabled() if isinstance(control, QAction) \
        else not control.testAttribute(Qt.WidgetAttribute.WA_ForceDisabled)


def menu_text(app_context, source: StateSource, text: str) -> tuple:
    """(text, enabled, state) for a menu entry; menus have no room for a notice, so the reason joins the text."""
    state = capability_state(app_context, source)
    if state is None or state.available:
        return text, True, state
    short = "checking…" if state.reason == CHECKING else "needs setup"
    return f"{text} ({short})", False, state


def gate_menu_action(menu, app_context, source: StateSource, action: QAction) -> QAction:
    """Grey out an entry that cannot run and add one link per missing item to the menu."""
    text, enabled, state = menu_text(app_context, source, action.text())
    if enabled:
        return action
    action.setText(text)
    action.setEnabled(False)
    offered = menu.property("setup_links") or []
    if state.reason != CHECKING and state.message not in offered:
        menu.setProperty("setup_links", [*offered, state.message])
        link = with_icon(menu.addAction(f"Set up: {state.message}"), "settings")
        link.triggered.connect(lambda *_: follow_link(app_context, state, menu.parentWidget()))
    return action


def add_gated_action(menu, app_context, source: StateSource, text: str, callback) -> QAction:
    """A menu entry that runs, or, when something is missing, says what and links to AI Setup."""
    action = menu.addAction(text)
    action.triggered.connect(lambda *_: callback())
    return gate_menu_action(menu, app_context, source, action)


def blueprint_state(app_context, blueprint, label: str = "") -> Optional[CapabilityState]:
    """What the steps of ``blueprint`` need, or None when nothing can be judged here."""
    service = getattr(app_context, "capability_service", None)
    if service is None or blueprint is None or not hasattr(service, "for_blueprint"):
        return None
    return service.for_blueprint(blueprint, label)
