"""
core/help/step_watchers.py

Watches the user do what the current tutorial step asks, then emits ``met``:

* ``click``: a mouse release on the target or anything inside it;
* ``type``: text typed into the target (a short pause after the last key, so the
  user can finish the word);
* ``until:<condition>``: a registered condition turns true (a dock opened, a tab
  was chosen).

Qt core only (duck-typed widgets); disarmed on every step change.
"""
from __future__ import annotations

from typing import Optional, TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer, Signal

from core.help.guidance import ADVANCE_CLICK, ADVANCE_TYPE, normalized_advance, until_condition

if TYPE_CHECKING:
    from core.help.models import TutorialStep
    from core.help.ui_target_registry import UITargetRegistry

CONDITION_POLL_MS = 250
CLICK_SETTLE_MS = 300            # let the click's own action run before the next step looks for its target
TYPE_PAUSE_MS = 1500
_TEXT_SIGNALS = ("textEdited", "textChanged")


class StepWatcher(QObject):
    met = Signal()

    def __init__(self, targets: "UITargetRegistry", parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._targets = targets
        self._target = None
        self._mode = ""
        self._condition = ""
        self._text_signal = None
        self._fired = False
        self._poll = QTimer(self)
        self._poll.setInterval(CONDITION_POLL_MS)
        self._poll.timeout.connect(self._check_condition)
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.timeout.connect(self._fire)

    @property
    def mode(self) -> str:
        return self._mode

    def arm(self, step: "TutorialStep", target) -> None:
        self.disarm()
        self._target, self._fired = target, False
        self._mode = normalized_advance(step.advance_condition)
        self._condition = until_condition(step)
        if self._condition:
            self._poll.start()
        elif self._mode == ADVANCE_CLICK:
            app = QCoreApplication.instance()
            if app is not None:
                app.installEventFilter(self)
        elif self._mode == ADVANCE_TYPE:
            self._connect_text(target)

    def disarm(self) -> None:
        self._poll.stop()
        self._settle.stop()
        app = QCoreApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        if self._text_signal is not None:
            try:
                self._text_signal.disconnect(self._on_text)
            except (RuntimeError, TypeError):
                pass
        self._text_signal = None
        self._target = None
        self._mode = self._condition = ""

    # ------------------------------------------------------------------

    def _check_condition(self) -> None:
        if self._condition and self._targets.is_met(self._condition):
            self._poll.stop()
            self._settle.start(CLICK_SETTLE_MS)

    def _connect_text(self, target) -> None:
        for name in _TEXT_SIGNALS:
            signal = getattr(target, name, None)
            if signal is not None and hasattr(signal, "connect"):
                signal.connect(self._on_text)
                self._text_signal = signal
                return

    def _on_text(self, *_args) -> None:
        self._settle.start(TYPE_PAUSE_MS)

    def eventFilter(self, obj, event) -> bool:
        if (self._mode == ADVANCE_CLICK and event.type() == QEvent.Type.MouseButtonRelease
                and self._inside_target(obj)):
            self._settle.start(CLICK_SETTLE_MS)
        return False

    def _inside_target(self, obj) -> bool:
        target = self._target
        try:
            while obj is not None:
                if obj is target:
                    return True
                obj = obj.parent()
        except RuntimeError:
            return False
        return False

    def _fire(self) -> None:
        if self._fired:
            return
        self._fired = True
        mode = self._mode
        self.disarm()
        if mode:
            self.met.emit()
