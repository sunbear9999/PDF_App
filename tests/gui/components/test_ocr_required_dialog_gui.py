"""The OCR prompt opens on needs_ocr, installs the engine, and drives OCR runs."""
import time
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from core.events.event_bus import EventBus
from core.events.domains.tool_events import OCRIntent, OCRStatus, OCRStatusPayload
from core.help.ui_target_registry import UITargetRegistry
from gui.components.dialogs.ocr_required_dialog import OcrRequiredDialog
from gui.managers.ocr_prompt_coordinator import OcrPromptCoordinator

APP = QApplication.instance() or QApplication([])
DETAILS = {"path": "/docs/book.pdf", "source_id": "s1", "reason": "needs_ocr",
           "summary": "39 of 39 sampled pages are scanned images with no text"}


def until(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        APP.processEvents()
        time.sleep(.002)
    APP.processEvents()
    assert predicate()


class _Models:
    def __init__(self, ready):
        self.ready = ready

    def status(self, _dep_id):
        return "ready" if self.ready else "missing"

    def list_dependencies(self, probe=True):
        return [{"id": "tesseract_ocr", "installable": True}]


def _ctx(ready=True):
    return SimpleNamespace(bus=EventBus(), model_dependency_service=_Models(ready),
                           help_service=SimpleNamespace(ui_target_registry=UITargetRegistry()))


def test_missing_engine_offers_install_and_disables_ocr():
    dialog = OcrRequiredDialog(_ctx(ready=False), DETAILS)
    dialog.show()
    assert not dialog.install_button.isHidden() and dialog.install_button.isEnabled()
    assert not dialog.replace_button.isEnabled() and not dialog.copy_button.isEnabled()
    dialog.close()


def test_run_ocr_emits_request_and_tracks_progress_to_completion():
    ctx = _ctx(ready=True)
    requests = []
    ctx.bus.ocr_action_requested.connect(lambda intent, payload: requests.append((intent, payload)))
    dialog = OcrRequiredDialog(ctx, DETAILS)
    dialog.show()
    assert dialog.install_button.isHidden()
    dialog.run_replace()
    intent, payload = requests[-1]
    assert intent == OCRIntent.RUN and payload.mode == "replace"
    assert payload.file_path == "/docs/book.pdf" and payload.source_id == "s1"
    ctx.bus.ocr_status_updated.emit(OCRStatus.RUNNING, OCRStatusPayload(
        status=OCRStatus.RUNNING, msg="Processing Page 3/10...", progress=3, total=10,
        file_path="/docs/book.pdf"))
    until(lambda: dialog.progress.value() == 3)
    ctx.bus.ocr_status_updated.emit(OCRStatus.COMPLETE, OCRStatusPayload(
        status=OCRStatus.COMPLETE, msg="OCR Complete!", file_path="/docs/book.pdf", mode="replace"))
    until(lambda: "restarted" in dialog.status.text())
    assert dialog.close_button.text() == "Close"
    dialog.close()


def test_status_for_other_files_is_ignored():
    ctx = _ctx(ready=True)
    dialog = OcrRequiredDialog(ctx, DETAILS)
    dialog.run_copy()
    ctx.bus.ocr_status_updated.emit(OCRStatus.ERROR, OCRStatusPayload(
        status=OCRStatus.ERROR, msg="boom", file_path="/docs/other.pdf"))
    APP.processEvents()
    assert dialog._running
    dialog.close()


def test_coordinator_opens_one_prompt_per_blocked_source():
    shown = []

    class _Manager:
        def show(self, _cls, key=None, singleton=False, factory=None):
            shown.append(key)
            return None
    ctx = _ctx()
    ctx.dialog_manager = _Manager()
    coordinator = OcrPromptCoordinator(ctx, None)
    ctx.bus.intelligence_state_changed.emit("source_intelligence_updated", {
        "source_id": "s1", "stage": "parsed_blocks", "status": "blocked",
        "reason": "needs_ocr", "details": {"path": "/docs/book.pdf"}})
    ctx.bus.intelligence_state_changed.emit("source_intelligence_updated", {
        "source_id": "s1", "stage": "sections", "status": "blocked", "error": "Waiting for: parsed_blocks"})
    ctx.bus.intelligence_state_changed.emit("source_intelligence_updated", {
        "source_id": "s2", "stage": "parsed_blocks", "status": "complete"})
    until(lambda: shown == ["ocr_required:s1"])
    coordinator.deleteLater()
