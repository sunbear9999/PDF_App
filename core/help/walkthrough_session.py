"""
core/help/walkthrough_session.py

One user going through one walkthrough: where they are, what is done, what is ticked.
Saved after every change. No widgets, so it can be tested and reused without a window.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, Signal

from core.help.walkthrough_models import WalkthroughProgress, WalkthroughSpec, WalkthroughStep


class WalkthroughSession(QObject):
    step_changed = Signal()
    progress_changed = Signal()             # something was done or ticked on the same step
    finished = Signal(str)                  # walkthrough id, the first time its end is reached

    def __init__(self, spec: WalkthroughSpec, store=None, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.spec, self._store = spec, store.place_for(spec) if store is not None else None
        self._visited: list[int] = []       # so Back retraces a detour
        self._load()

    def _load(self) -> None:
        self.progress = self._store.load_walkthrough(self.spec) if self._store is not None else WalkthroughProgress()
        self.index = max(0, self.spec.index_of(self.progress.step_id))
        self._visited.clear()

    def reload(self) -> None:
        """Another copy of the example is open: go on at the user's place in that one."""
        self._load()
        self.step_changed.emit()

    @property
    def step(self) -> WalkthroughStep:
        return self.spec.steps[self.index]

    @property
    def is_last(self) -> bool:
        return self._following() is None

    def is_done(self, step_id: str = "") -> bool:
        return (step_id or self.step.id) in self.progress.done

    @property
    def done_count(self) -> int:
        return sum(step.id in self.progress.done for step in self.spec.steps)

    def is_checked(self, check_id: str) -> bool:
        return f"{self.step.id}.{check_id}" in self.progress.checked

    # ------------------------------------------------------------- moving

    def next(self, done: bool = True) -> None:
        """On to the next step. ``done=False`` skips this one without counting it."""
        if done:
            self.progress.done.add(self.step.id)
        following = self._following()
        if following is not None:
            self._visited.append(self.index)
            self._move(following)
            return
        first_time, self.progress.completed = not self.progress.completed, True
        self._save()
        self.step_changed.emit()
        if first_time:
            self.finished.emit(self.spec.id)

    def back(self) -> None:
        if self.index > 0 or self._visited:
            self._move(self._visited.pop() if self._visited else self.index - 1)

    def go_to(self, index: int) -> None:
        if 0 <= index < len(self.spec.steps) and index != self.index:
            self._visited.append(self.index)
            self._move(index)

    def go_to_step(self, step_id: str) -> None:
        self.go_to(self.spec.index_of(step_id))

    def _following(self) -> Optional[int]:
        named = self.spec.index_of(self.step.next) if self.step.next else -1
        index = named if named >= 0 else self.index + 1
        return index if index < len(self.spec.steps) else None

    def _move(self, index: int) -> None:
        self.index = index
        self._save()
        self.step_changed.emit()

    # ------------------------------------------------------------- marking

    def mark_done(self) -> None:
        if not self.is_done():
            self.progress.done.add(self.step.id)
            self._save()
            self.progress_changed.emit()

    def set_checked(self, check_id: str, checked: bool) -> None:
        key = f"{self.step.id}.{check_id}"
        (self.progress.checked.add if checked else self.progress.checked.discard)(key)
        self._save()
        self.progress_changed.emit()

    def reset(self) -> None:
        self.progress, self.index = WalkthroughProgress(), 0
        self._visited.clear()
        if self._store is not None:
            self._store.reset_walkthrough(self.spec.id)
        self.step_changed.emit()

    def _save(self) -> None:
        self.progress.step_id, self.progress.version = self.step.id, self.spec.version
        if self._store is not None:
            self._store.save_walkthrough(self.spec.id, self.progress)
