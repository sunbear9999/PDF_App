"""One queue for every installation: order, cancelling, and installers Papyrus cannot stop."""
import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from core.services.system.install_manager import InstallManager, InstallState
from core.utils import resumable_download
from core.utils.cancellation import InstallerStillRunning
from core.utils.resumable_download import download
from gui.components.install_queue_panel import InstallQueuePanel

APP = QApplication.instance() or QApplication([])


def until(predicate, seconds=5):
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        APP.processEvents()
        time.sleep(.005)
    APP.processEvents()
    assert predicate()


@pytest.fixture
def manager():
    queue = InstallManager()
    yield queue
    queue.shutdown()


def test_jobs_run_one_at_a_time_in_order(manager):
    running, order, most = [], [], []

    def work(name):
        def run(report):
            running.append(name)
            most.append(len(running))
            report.progress("half", 50)
            time.sleep(.02)
            running.remove(name)
            order.append(name)
        return run
    for name in "abc":
        manager.submit(name, name.upper(), work(name))
    assert manager.job("b").message == "Waiting for A"
    until(lambda: not manager.busy())
    assert order == ["a", "b", "c"] and max(most) == 1
    assert manager.job("c").state is InstallState.DONE and manager.job("c").percent == 100


def test_a_stalled_download_is_cancelled_and_the_next_one_starts(manager, tmp_path, file_server, monkeypatch):
    """What happened on Windows: the language identifier stalled, and GeoNames could not start."""
    monkeypatch.setattr(resumable_download, "STALL_SECONDS", 600)
    url, finished = file_server.add("big", b"x" * 50_000, "stall"), []
    manager.submit("language", "Language identifier", lambda _r: download(url, str(tmp_path / "big")), finished.append)
    manager.submit("geonames", "GeoNames", lambda _r: None, finished.append)
    until(lambda: file_server.requests)
    began = time.monotonic()
    manager.cancel("language")
    assert manager.job("language").state is InstallState.CANCELLING
    until(lambda: len(finished) == 2)
    assert time.monotonic() - began < 2
    assert [job.state for job in finished] == [InstallState.CANCELLED, InstallState.DONE]
    assert not list(tmp_path.iterdir())


def test_a_failure_keeps_its_whole_message_and_does_not_block(manager):
    def broken(report):
        report.log("step one")
        raise OSError("x" * 500)
    manager.submit("a", "A", broken)
    manager.submit("b", "B", lambda _r: {"ok": False, "error": "no"})
    manager.submit("c", "C", lambda _r: {"ok": True})
    until(lambda: not manager.busy())
    assert manager.job("a").error == "x" * 500 and "step one" in manager.job("a").details
    assert [manager.job(k).state for k in "abc"] == [InstallState.FAILED, InstallState.FAILED, InstallState.DONE]


def test_a_waiting_job_is_cancelled_at_once_and_a_second_request_is_the_same_job(manager):
    release, ran = threading.Event(), []
    first = manager.submit("a", "A", lambda _r: release.wait(5))
    assert manager.submit("a", "A", lambda _r: ran.append("again")) is first
    manager.submit("b", "B", lambda _r: ran.append("b"))
    manager.cancel("b")
    assert manager.job("b").state is InstallState.CANCELLED
    release.set()
    until(lambda: not manager.busy())
    assert ran == []


def test_an_installer_that_stays_open_is_not_started_twice(manager):
    from core.utils import subprocess_utils
    import sys
    outside = subprocess_utils.popen([sys.executable, "-c", "import time;time.sleep(60)"])

    def installer(_report):
        raise InstallerStillRunning("the Tesseract installer", [outside.pid])
    try:
        manager.submit("ocr", "Tesseract", installer)
        until(lambda: not manager.busy())
        assert manager.job("ocr").state is InstallState.CANCELLED and "still open" in manager.job("ocr").error
        assert "still open" in manager.submit("ocr", "Tesseract", lambda _r: None).error
        manager.submit("other", "Other", lambda _r: None)
        until(lambda: manager.job("other").state is InstallState.DONE)
    finally:
        outside.kill()
        outside.wait()
    manager.submit("ocr", "Tesseract", lambda _r: None)
    until(lambda: manager.job("ocr").state is InstallState.DONE)


def test_the_panel_shows_running_waiting_and_failed_jobs(manager):
    release = threading.Event()

    def slow(report):
        report.progress("Downloading 10 of 20 MB", 50)
        while not (release.is_set() or report.cancelled()):
            time.sleep(.005)
        raise RuntimeError("The disk is full.")
    manager.submit("a", "Language identifier", slow)
    manager.submit("b", "GeoNames", lambda _r: None)
    panel = InstallQueuePanel(manager, None)          # opened after the installation began
    until(lambda: panel._rows["a"].bar.value() == 50)
    assert panel._rows["a"].message.text() == "Downloading 10 of 20 MB"
    assert "Waiting for Language identifier" == panel._rows["b"].message.text()
    release.set()
    until(lambda: not manager.busy())
    assert set(panel._rows) == {"a"} and not panel._rows["a"].copy_button.isHidden()
    panel._rows["a"].copy_button.click()
    assert "The disk is full." in APP.clipboard().text()
    panel._rows["a"].dismiss_button.click()
    assert panel.isHidden() and not panel._rows
    panel.deleteLater()


def test_every_ai_setup_download_uses_the_queue(tmp_path, monkeypatch):
    """Ollama, chat models, voices and Piper had no Cancel; Piper's button asked for a voice that does not exist."""
    from core.backends import tts_backend
    from core.events.domains.ai_setup_events import PIPER_PROGRAM, AISetupEvent, AISetupIntent, AISetupPayload
    from core.events.event_bus import EventBus
    from core.services.ai.ai_setup_service import AISetupService
    calls, events, bus, queue = [], [], EventBus(), InstallManager()
    monkeypatch.setattr(tts_backend, "install_piper", lambda progress, _dir: calls.append("piper"))
    monkeypatch.setattr(tts_backend, "pull_voice", lambda voice, progress, _dir: calls.append(voice))

    def plugin_pull(model, progress):                  # a backend that knows nothing about cancelling
        for _ in range(2000):
            progress("working", 1)
            time.sleep(.002)
        calls.append(model)
    spec = SimpleNamespace(id="x", name="X", catalog=[], is_installed=lambda: False, pull_model=plugin_pull,
                           install=lambda progress: calls.append("backend"))
    registry = SimpleNamespace(get=lambda _id: spec, get_all=lambda: [spec])
    service = AISetupService(registry, SimpleNamespace(ai_enabled=False), str(tmp_path), bus, install_manager=queue)
    bus.ai_setup_state_changed.connect(lambda event, payload: events.append((event, payload)))
    for intent, ids in ((AISetupIntent.PULL_MODEL, {"backend_id": "x", "model_id": "m"}),
                        (AISetupIntent.INSTALL_BACKEND, {"backend_id": "x"}),
                        (AISetupIntent.PULL_TTS_VOICE, {"voice_id": PIPER_PROGRAM}),
                        (AISetupIntent.PULL_TTS_VOICE, {"voice_id": "v"})):
        bus.ai_setup_action_requested.emit(intent, AISetupPayload(**ids))
    until(lambda: any(event is AISetupEvent.PROGRESS for event, _ in events))
    queue.cancel("model:x:m")
    until(lambda: not queue.busy())
    assert calls == ["backend", "piper", "v"]
    failed = [payload for event, payload in events if event is AISetupEvent.OPERATION_FAILED]
    assert [payload.model_id for payload in failed] == ["m"] and failed[0].data["cancelled"]
    service.deleteLater()
