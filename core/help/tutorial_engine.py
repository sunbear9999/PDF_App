"""
core/help/tutorial_engine.py

State machine governing tutorial execution.

The engine is a pure QObject with no widget imports. It emits signals
that the GUI overlay connects to. All temporary connections are cleaned
up on cancel, completion, and failure.

States:
    IDLE → PREPARING → WAITING_FOR_TARGET → DISPLAYING_STEP
         → WAITING_FOR_INTERACTION → ADVANCING → [DISPLAYING_STEP | COMPLETED]
    Any → CANCELLED (cancel() called)
    WAITING_FOR_TARGET → FAILED (target not found within timeout)
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import List, Optional, TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer, Signal

from core.help.guidance import expand_steps, until_condition
from core.help.models import TutorialDefinition, TutorialState, TutorialStep
from core.help.step_watchers import StepWatcher
from core.utils.managed_signal_mixin import _ManagedSignalMixin
from core.help.ui_target_registry import is_showing

if TYPE_CHECKING:
    from core.help.tutorial_registry import TutorialRegistry
    from core.help.ui_target_registry import UITargetRegistry
    from core.help.action_executor import ApprovedActionExecutor
    from core.events.event_bus import EventBus

log = logging.getLogger(__name__)

_POLL_INTERVAL_MS = 200
_POLL_TIMEOUT_MS = 5000


class TutorialEngine(QObject, _ManagedSignalMixin):
    """
    Drives a single tutorial from start to completion (or cancellation).

    The GUI layer connects to the signals below; the engine never imports
    any widget classes.
    """

    # Signals consumed by TutorialOverlay / HelpGUICoordinator
    state_changed = Signal(object)           # TutorialState
    step_ready = Signal(object, object)      # TutorialStep, QWidget (target)
    last_step_done = Signal()                # done by the user; its text stays until they press Finish
    tutorial_completed = Signal(str)         # tutorial_id
    tutorial_cancelled = Signal(str)         # tutorial_id
    tutorial_failed = Signal(str, str)       # tutorial_id, reason

    def __init__(
        self,
        tutorial_registry: "TutorialRegistry",
        ui_target_registry: "UITargetRegistry",
        action_executor: "ApprovedActionExecutor",
        event_bus: "EventBus",
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._init_signal_tracking()

        self._registry = tutorial_registry
        self._targets = ui_target_registry
        self._executor = action_executor
        self._bus = event_bus

        self._state = TutorialState.IDLE
        self._current_tutorial: Optional[TutorialDefinition] = None
        self._current_step_index: int = 0
        self._single_step_mode: bool = False

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(_POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._poll_for_target)
        self._poll_elapsed_ms: int = 0
        # Steps advance by themselves once the user does what they ask (click, type, open).
        self._watcher = StepWatcher(ui_target_registry, self)
        self._watcher.met.connect(self._on_step_done_by_user)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def state(self) -> TutorialState:
        return self._state

    @property
    def current_step(self) -> Optional[TutorialStep]:
        if (
            self._current_tutorial
            and 0 <= self._current_step_index < len(self._current_tutorial.steps)
        ):
            return self._current_tutorial.steps[self._current_step_index]
        return None

    @property
    def step_count(self) -> int:
        return len(self._current_tutorial.steps) if self._current_tutorial else 0

    @property
    def current_step_index(self) -> int:
        return self._current_step_index

    @property
    def is_single_step(self) -> bool:
        return self._single_step_mode

    def start_single_step(self, step: TutorialStep, title: str = "Spotlight") -> bool:
        """Highlight one UI target. Docks or tabs it needs open become guided steps first."""
        if not step or not step.target_id:
            return False
        return self.start_steps([step], title=title, tutorial_id=f"_spotlight.{step.id}")

    def start_steps(self, steps: List[TutorialStep], title: str = "Guide", tutorial_id: str = "") -> bool:
        """Run an ad-hoc guided sequence (walkthrough "Show me" hooks), cancelling any running one."""
        steps = [step for step in steps or [] if step and step.target_id]
        if not steps:
            return False
        if self._state not in (
            TutorialState.IDLE,
            TutorialState.COMPLETED,
            TutorialState.CANCELLED,
            TutorialState.FAILED,
        ):
            self.cancel()
        expanded = expand_steps(steps, self._targets)
        self._single_step_mode = len(expanded) == 1
        self._current_tutorial = TutorialDefinition(
            id=tutorial_id or f"_guide.{steps[0].id}", title=title, steps=expanded)
        self._current_step_index = 0
        self._set_state(TutorialState.PREPARING)
        self._advance_to_step(0)
        return True

    def start_tutorial(self, tutorial_id: str) -> bool:
        """
        Begin a tutorial. Returns False if the tutorial is unknown or one is already running.
        Cancels any in-progress tutorial before starting if called while active.
        """
        if self._state not in (
            TutorialState.IDLE,
            TutorialState.COMPLETED,
            TutorialState.CANCELLED,
            TutorialState.FAILED,
        ):
            log.warning("TutorialEngine: cannot start %r while in state %s", tutorial_id, self._state)
            return False

        tutorial = self._registry.get(tutorial_id)
        if tutorial is None:
            log.warning("TutorialEngine: tutorial %r not found", tutorial_id)
            return False
        if not tutorial.steps:
            log.warning("TutorialEngine: tutorial %r has no steps", tutorial_id)
            return False

        self._current_tutorial = replace(tutorial, steps=expand_steps(list(tutorial.steps), self._targets))
        self._current_step_index = 0
        self._set_state(TutorialState.PREPARING)
        self._advance_to_step(0)
        return True

    def advance(self) -> None:
        """Move to the next step (called when user clicks Next or the advance condition is met)."""
        if self._state != TutorialState.WAITING_FOR_INTERACTION:
            return
        self._watcher.disarm()
        self._set_state(TutorialState.ADVANCING)
        next_index = self._current_step_index + 1
        if not self._current_tutorial or next_index >= len(self._current_tutorial.steps):
            self._complete()
        else:
            self._advance_to_step(next_index)

    def go_back(self) -> None:
        """Move to the previous step."""
        if self._state != TutorialState.WAITING_FOR_INTERACTION:
            return
        prev = self._current_step_index - 1
        if prev >= 0:
            self._watcher.disarm()
            self._advance_to_step(prev, direction=-1)

    def cancel(self) -> None:
        """Cancel the running tutorial and clean up all connections."""
        tid = self._current_tutorial.id if self._current_tutorial else ""
        self._stop_poll()
        self._watcher.disarm()
        self._disconnect_all_tracked()
        self._set_state(TutorialState.CANCELLED)
        self.tutorial_cancelled.emit(tid)
        self._reset()

    # ------------------------------------------------------------------
    # Internal state transitions
    # ------------------------------------------------------------------

    def _advance_to_step(self, index: int, direction: int = 1) -> None:
        index = self._skip_done(index, direction)
        if index is None:
            self._complete()
            return
        self._current_step_index = index
        step = self._current_tutorial.steps[index]

        # Execute any declarative before_actions (open dock, focus widget, etc.)
        self._executor.execute_many(step.before_actions)

        # Try to resolve the target immediately; poll if it isn't ready yet
        self._set_state(TutorialState.WAITING_FOR_TARGET)
        target = self._targets.resolve(step.target_id)
        if is_showing(target):
            self._on_target_found(target)
        else:
            self._start_poll()              # not built yet, or hidden behind another tab

    def _skip_done(self, index: int, direction: int) -> Optional[int]:
        """Pass over guided steps already done ("open the dock" when it is open)."""
        steps = self._current_tutorial.steps
        while 0 <= index < len(steps):
            condition = until_condition(steps[index])
            if not condition or not self._targets.is_met(condition):
                return index
            index += direction
        if index < 0:                       # went back past satisfied guides: resume forwards
            return self._skip_done(0, 1)
        return None

    def _on_step_done_by_user(self) -> None:
        """Go on by itself, except from the last text: only the user closes that one."""
        if self.on_last_step:
            self.last_step_done.emit()
        else:
            self.advance()

    @property
    def on_last_step(self) -> bool:
        return self._state == TutorialState.WAITING_FOR_INTERACTION and self._current_step_index == self.step_count - 1

    def note_done(self) -> None:
        """The walkthrough noticed that its step is done. A guide still on the way there goes on."""
        if self.on_last_step:
            self._watcher.disarm()
            self.last_step_done.emit()

    def _start_poll(self) -> None:
        self._poll_elapsed_ms = 0
        self._poll_timer.start()

    def _stop_poll(self) -> None:
        self._poll_timer.stop()
        self._poll_elapsed_ms = 0

    def _poll_for_target(self) -> None:
        self._poll_elapsed_ms += _POLL_INTERVAL_MS
        step = self.current_step
        if step is None:
            self._stop_poll()
            return
        target = self._targets.resolve(step.target_id)
        if is_showing(target):
            self._stop_poll()
            self._on_target_found(target)
        elif self._poll_elapsed_ms >= _POLL_TIMEOUT_MS:
            self._stop_poll()
            self._fail(
                f"Target '{step.target_id}' was not found after "
                f"{_POLL_TIMEOUT_MS // 1000}s. The dock or panel may be closed or behind another tab."
            )

    def _on_target_found(self, target) -> None:
        self._set_state(TutorialState.DISPLAYING_STEP)
        step = self.current_step
        if step:
            self.step_ready.emit(step, target)
            self._set_state(TutorialState.WAITING_FOR_INTERACTION)
            self._watcher.arm(step, target)

    def _complete(self) -> None:
        tid = self._current_tutorial.id if self._current_tutorial else ""
        self._stop_poll()
        self._watcher.disarm()
        self._disconnect_all_tracked()
        self._set_state(TutorialState.COMPLETED)
        self.tutorial_completed.emit(tid)
        self._reset()

    def _fail(self, reason: str) -> None:
        tid = self._current_tutorial.id if self._current_tutorial else ""
        log.warning("TutorialEngine: tutorial %r failed — %s", tid, reason)
        self._stop_poll()
        self._watcher.disarm()
        self._disconnect_all_tracked()
        self._set_state(TutorialState.FAILED)
        self.tutorial_failed.emit(tid, reason)
        self._reset()

    def _reset(self) -> None:
        self._current_tutorial = None
        self._current_step_index = 0
        self._single_step_mode = False

    def _set_state(self, state: TutorialState) -> None:
        self._state = state
        self.state_changed.emit(state)
