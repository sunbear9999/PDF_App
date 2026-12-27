"""Installer cancellation, shared operation exclusion and catalog diagnostics; no downloads."""
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

from core.services.intelligence import model_installation
from core.services.intelligence.model_dependency_service import ModelDependencyService


def test_cancel_running_package_command_terminates_subprocess():
    stop, started = threading.Event(), threading.Event()
    def cancel():
        started.set()
        return stop.is_set()
    result = []
    worker = threading.Thread(target=lambda: result.append(model_installation.run_package_command(
        [sys.executable, "-c", "import time; time.sleep(15)"], lambda _: None, cancel)))
    worker.start()
    assert started.wait(2)
    stop.set()
    worker.join(2)
    assert not worker.is_alive() and result == [{"ok": False, "cancelled": True, "error": "Cancelled"}]


def test_precancelled_package_command_does_not_spawn(monkeypatch):
    spawn = Mock()
    monkeypatch.setattr(model_installation.subprocess, "Popen", spawn)
    assert not model_installation.run_package_command(["unused"], lambda _: None, lambda: True)["ok"]
    spawn.assert_not_called()


def test_optional_runtime_install_uses_active_python_and_only_missing_modules(monkeypatch):
    monkeypatch.setattr(model_installation.importlib.util, "find_spec", lambda key: None if key == "onnxruntime" else object())
    command = Mock(return_value={"ok": True})
    monkeypatch.setattr(model_installation, "run_package_command", command)
    assert model_installation.ensure_runtimes(SimpleNamespace(runtime_modules=["onnxruntime", "tokenizers"]), lambda _: None, None)["ok"]
    assert command.call_args.args[0] == [sys.executable, "-m", "pip", "install", "onnxruntime"]


def test_shared_model_operation_lock_and_errors_visible_in_catalog(tmp_path):
    service = ModelDependencyService(str(tmp_path))
    identity = service.list_dependencies()[0]["id"]
    service._install = Mock(return_value={"ok": False, "error": "Download unavailable"})
    assert not service.install(identity)["ok"]
    assert next(row for row in service.list_dependencies() if row["id"] == identity)["last_error"] == "Download unavailable"
    assert service._install_lock.acquire(blocking=False)
    try:
        assert "in progress" in service.install(identity)["error"]
        assert "in progress" in service.perform_operation(identity, action="validate")["error"]
    finally:
        service._install_lock.release()
    service.validate = Mock(return_value={"ok": True})
    assert service.perform_operation(identity, action="validate")["ok"]
    assert next(row for row in service.list_dependencies() if row["id"] == identity)["last_error"] == ""
