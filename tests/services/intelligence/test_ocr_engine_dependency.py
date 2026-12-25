"""Tesseract appears in AI Setup as an installable system dependency."""
import sys

from core.services.intelligence import model_installation
from core.services.intelligence.model_dependency_service import ModelDependencyService


def _row(service):
    return next(dep for dep in service.list_dependencies() if dep["id"] == "tesseract_ocr")


def test_tesseract_is_listed_and_reports_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(model_installation, "tesseract_path", lambda: "")
    monkeypatch.setattr(model_installation, "install_command", lambda: ["pkexec", "apt-get"])
    row = _row(ModelDependencyService(models_root=str(tmp_path)))
    assert row["kind"] == "system"
    assert row["status"] == "missing"
    assert row["installable"] is True


def test_install_runs_package_command_then_confirms(tmp_path, monkeypatch):
    installed = {"done": False}
    monkeypatch.setattr(model_installation, "install_command", lambda: [sys.executable, "-c", "pass"])
    monkeypatch.setattr(model_installation, "tesseract_path",
                        lambda: "/usr/bin/tesseract" if installed["done"] else "")
    service = ModelDependencyService(models_root=str(tmp_path))
    original = model_installation.run_package_command

    def run(cmd, log, cancelled=None):
        result = original(cmd, log, cancelled)
        installed["done"] = True
        return result
    monkeypatch.setattr(model_installation, "run_package_command", run)
    result = service.install("tesseract_ocr")
    assert result["ok"] and result["status"] == "ready"


def test_install_without_package_manager_explains_manual_steps(tmp_path, monkeypatch):
    monkeypatch.setattr(model_installation, "install_command", lambda: None)
    monkeypatch.setattr(model_installation, "tesseract_path", lambda: "")
    service = ModelDependencyService(models_root=str(tmp_path))
    assert _row(service)["installable"] is False
    result = service.install("tesseract_ocr")
    assert not result["ok"] and "package manager" in result["error"]


def test_failed_install_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(model_installation, "install_command",
                        lambda: [sys.executable, "-c", "import sys; sys.exit(126)"])
    monkeypatch.setattr(model_installation, "tesseract_path", lambda: "")
    result = ModelDependencyService(models_root=str(tmp_path)).install("tesseract_ocr")
    assert not result["ok"] and "not authorised" in result["error"]
