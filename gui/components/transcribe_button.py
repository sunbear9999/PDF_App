"""Starts local transcription of the open recording; shown only while it has no transcript."""
from __future__ import annotations

from PySide6.QtWidgets import QPushButton

from core.events.domains.document_events import SourceIntent, SourcePayload
from gui.components.capability_gate import CapabilityGate
from gui.icons import with_icon


class TranscribeButton(QPushButton):
    def __init__(self, app_context, player) -> None:
        super().__init__("Transcribe", player)
        self._player = player
        with_icon(self, "write")
        self.setToolTip("Write out the speech on this computer. Nothing is sent anywhere.")
        self.clicked.connect(self._start)
        self.gate = CapabilityGate(app_context, "source.transcription", [self], player)
        self.gate.changed.connect(self.sync)
        self.sync()

    def sync(self, *_args, status: str = "") -> None:
        """Hidden once there is a transcript, off while one is being written."""
        wanted = bool(self._player.source_id) and not self._player.segments
        self.setVisible(wanted)
        self.setEnabled(status != "running")
        if not wanted:
            self.gate.notice.hide()
        else:
            self.gate.notice.show_state(self.gate.state)

    def _start(self) -> None:
        self.setEnabled(False)
        self._player.bus.source_action_requested.emit(SourceIntent.TRANSCRIBE, SourcePayload(
            source_id=self._player.source_id, path=self._player.video_path))
