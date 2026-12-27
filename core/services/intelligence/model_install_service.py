"""Puts installing, importing and checking local models on the application's install queue.

The result is announced from here, so the rest of the app learns about a new model even when
the window that asked for it was closed meanwhile.
"""
from __future__ import annotations

from typing import Optional

from core.events.domains.intelligence_events import IntelligenceEvent, ProcessingStatePayload
from core.services.system.install_manager import InstallJob, InstallManager

LABELS = {"install": "{}", "import": "{} (from a folder)", "validate": "Check of {}"}


class ModelInstallService:
    def __init__(self, installs: InstallManager, models, bus=None) -> None:
        self.installs, self.models, self.bus = installs, models, bus

    @staticmethod
    def key(dep_id: str) -> str:
        return f"dependency:{dep_id}"

    def job(self, dep_id: str) -> Optional[InstallJob]:
        return self.installs.job(self.key(dep_id))

    def cancel(self, dep_id: str) -> None:
        self.installs.cancel(self.key(dep_id))

    def start(self, dep_id: str, action: str = "install", source_dir: str = "") -> InstallJob:
        spec = self.models.get(dep_id)
        label = LABELS[action].format(getattr(spec, "label", "") or dep_id)

        def run(report) -> dict:
            def progress(current: int, total: int, message: str) -> None:
                report.progress(message, int(current * 100 / total) if total else -1)
            return self.models.perform_operation(dep_id, action=action, source_dir=source_dir, log=report.log,
                                                 progress=progress, cancel_check=report.cancelled)

        return self.installs.submit(self.key(dep_id), label, run, lambda _job: self._announce(dep_id))

    def remove(self, dep_id: str) -> dict:
        result = self.models.remove(dep_id)
        if result.get("ok"):
            self._announce(dep_id)
        return result

    def _announce(self, dep_id: str) -> None:
        if self.bus is not None:
            self.bus.intelligence_state_changed.emit(
                IntelligenceEvent.MODEL_DEPENDENCY_CHANGED, ProcessingStatePayload(dependency_id=dep_id))
