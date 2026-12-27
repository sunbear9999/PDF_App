"""Answers "can this run now, and if not, what is missing?" for the whole application.

Answers come from the last reading and are immediate. A new reading is taken in the background
whenever something was installed, removed, chosen or switched, or a project was opened. This
service only judges operations: saved results always stay readable, whatever is installed.
"""
from __future__ import annotations

import time
from dataclasses import replace
from typing import Iterable, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from core.events.domains.intelligence_events import IntelligenceEvent
from core.models.capability_models import CapabilitySpec, CapabilityState, SetupFacts
from core.registries.capability_registry import CapabilityRegistry
from core.registries.step_requirements import blueprint_requirements
from core.services._shared.qt_tasks import CallableWorker
from core.services.system.capability_builtins import STAGE_PREFIX, stage_capability

SETTLE_MS = 250                 # several changes arrive together after an installation
OLD_AFTER_S = 20.0


class CapabilityService(QObject):
    changed = Signal()

    def __init__(self, registry: CapabilityRegistry, reader, bus=None, installs=None, *, stages=None,
                 node_types=None, step_library=None, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.registry, self._reader, self._installs = registry, reader, installs
        self._stages, self._node_types, self._step_library = stages, node_types, step_library
        self._facts = SetupFacts()
        self._worker: Optional[CallableWorker] = None
        self._found: Optional[SetupFacts] = None
        self._again = False
        self._closing = False
        self._read_at = 0.0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SETTLE_MS)
        self._timer.timeout.connect(self._start)
        self._connect(bus)

    def _connect(self, bus) -> None:
        if self._installs is not None:
            self._installs.changed.connect(self._install_changed)
        for name in ("ai_setup_state_changed", "ai_availability_changed", "active_model_changed", "project_loaded"):
            signal = getattr(bus, name, None)
            if signal is not None:
                signal.connect(self.refresh)
        if getattr(bus, "intelligence_state_changed", None) is not None:
            bus.intelligence_state_changed.connect(self._intelligence_changed)

    # ------------------------------------------------------------- answers

    @property
    def facts(self) -> SetupFacts:
        return self._facts

    def state(self, capability_id: str) -> CapabilityState:
        spec = self.registry.get(capability_id)
        if spec is None and capability_id.startswith(STAGE_PREFIX) and self._stages is not None:
            stage = self._stages.get(capability_id[len(STAGE_PREFIX):])       # added by a plugin
            spec = stage_capability(stage) if stage is not None else None
        if spec is None:
            raise KeyError(f"Unknown capability '{capability_id}'.")
        return self.registry.evaluate(spec, self._facts)

    def available(self, capability_id: str) -> bool:
        return self.state(capability_id).available

    def for_requirements(self, requirement_ids: Iterable[str], label: str) -> CapabilityState:
        return self.registry.evaluate(CapabilitySpec("custom", label, tuple(requirement_ids)), self._facts)

    def together(self, capability_ids: Iterable[str], label: str) -> CapabilityState:
        """One answer for several features at once; what they share is named once."""
        needed = []
        for capability_id in capability_ids:
            needed += [item.id for item in self.state(capability_id).requirements if item.id not in needed]
        return self.for_requirements(needed, label)

    def for_blueprint(self, blueprint, label: str = "") -> CapabilityState:
        """What the steps of a blueprint need, all together."""
        library = getattr(self._step_library, "get_step", None)
        needed = blueprint_requirements(blueprint, self._node_types, library)
        return self.for_requirements(needed, label or f"“{getattr(blueprint, 'name', '') or 'This tool'}”")

    # ------------------------------------------------------------- readings

    def refresh(self, *_args) -> None:
        if not self._closing:
            self._timer.start()

    def refresh_if_old(self) -> None:
        """Something may have been installed outside Papyrus."""
        if time.monotonic() - self._read_at > OLD_AFTER_S:
            self.refresh()

    def refresh_now(self) -> None:
        """Read in this thread: for tests and tools."""
        self._apply(self._reader.read())

    def shutdown(self) -> None:
        self._closing = True
        self._timer.stop()
        if self._worker is not None:
            self._worker.wait(10_000)

    def _start(self) -> None:
        if self._worker is not None:
            self._again = True
            return
        self._found = None
        self._worker = CallableWorker(self._read)                    # no parent: see CallableWorker
        self._worker.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        self._worker.start()

    def _read(self) -> None:
        self._found = self._reader.read()

    def _finished(self) -> None:
        worker, found = self._worker, self._found
        if worker is None:
            return
        worker.wait()
        self._worker = None
        if self._closing:
            return
        self._read_at = time.monotonic()
        if found is not None:
            self._apply(found)
        if self._again:
            self._again = False
            self.refresh()

    def _apply(self, facts: SetupFacts) -> None:
        if facts != self._facts:
            self._facts = facts
            self.changed.emit()

    def _install_changed(self, _key: str) -> None:
        """Progress arrives often: only the list of running installations is looked at here."""
        installing = self._reader.installing()
        if self._facts.known and installing != self._facts.installing:
            finished = self._facts.installing - installing
            self._apply(replace(self._facts, installing=installing))
            if finished:
                self.refresh()

    def _intelligence_changed(self, event, _payload) -> None:
        if event in (IntelligenceEvent.MODEL_DEPENDENCY_CHANGED, IntelligenceEvent.PROCESSING_POLICY_CHANGED):
            self.refresh()
