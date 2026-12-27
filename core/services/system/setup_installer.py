"""Installs, cancels, removes and switches on setup items through the services that own them."""
from __future__ import annotations

from typing import Iterable, Optional

from core.events.domains.ai_setup_events import PIPER_PROGRAM, AISetupIntent, AISetupPayload
from core.services.system.install_manager import InstallJob
from core.services.system.setup_items import SetupItem


class SetupInstaller:
    def __init__(self, bus, installs, model_installs) -> None:
        self._bus, self._installs, self._models = bus, installs, model_installs

    def job(self, item: SetupItem) -> Optional[InstallJob]:
        return self._installs.job(item.job_key) if self._installs is not None else None

    def install(self, items: Iterable[SetupItem]) -> None:
        """In this order: a model waits in the queue until the program that runs it is there."""
        for item in items:
            job = self.job(item)
            if job is None or not job.active:
                self._start(item)

    def cancel(self, item: SetupItem) -> None:
        self._installs.cancel(item.job_key)

    def remove(self, item: SetupItem) -> str:
        """The reason it could not be removed, or ""."""
        if item.kind == "dependency":
            result = self._models.remove(item.ident)
            return "" if result.get("ok") else str(result.get("error") or "It could not be removed.")
        if item.kind == "backend":
            self._send(AISetupIntent.UNINSTALL_BACKEND, backend_id=item.ident)
        elif item.kind == "model":
            self._send(AISetupIntent.REMOVE_MODEL, backend_id=item.backend_id, model_id=item.ident)
        elif item.kind == "voice":
            self._send(AISetupIntent.REMOVE_TTS_VOICE, voice_id=item.ident)
        return ""

    def _start(self, item: SetupItem) -> None:
        if item.kind == "dependency":
            self._models.start(item.ident)
        elif item.kind == "backend":
            self._send(AISetupIntent.INSTALL_BACKEND, backend_id=item.ident)
        elif item.kind == "model":
            self._send(AISetupIntent.PULL_MODEL, backend_id=item.backend_id, model_id=item.ident)
        elif item.kind == "program":
            self._send(AISetupIntent.PULL_TTS_VOICE, voice_id=PIPER_PROGRAM)
        elif item.kind == "voice":
            self._send(AISetupIntent.PULL_TTS_VOICE, voice_id=item.ident)

    def _send(self, intent: AISetupIntent, **ids) -> None:
        self._bus.ai_setup_action_requested.emit(intent, AISetupPayload(**ids))
