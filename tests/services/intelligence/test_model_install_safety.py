"""A model counts as installed only when it is complete, and a failed replacement keeps the old one."""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

from core.models.model_dependency_models import ModelDependencySpec
from core.services.intelligence import model_dependency_service, model_download, model_installation
from core.services.intelligence.model_dependency_service import ModelDependencyService
from core.utils import file_ops, resumable_download

FILES = {"model.onnx": os.urandom(1_500_000), "tokenizer.json": b"{}"}


def _sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def service(tmp_path, file_server, monkeypatch):
    monkeypatch.setattr(resumable_download, "RETRY_WAITS_S", (0.01,))
    monkeypatch.setattr(model_download, "HOST", file_server.add("", b"").rstrip("/"))
    monkeypatch.setattr(model_dependency_service, "validate_model", model_dependency_service.check_files)
    made = ModelDependencyService(str(tmp_path / "models"))
    made._specs = [ModelDependencySpec(
        id="m", label="M", description="", kind="onnx_hf", hf_repo="o/r", hf_revision="v1",
        hf_files={name: [name] for name in FILES}, dest_dir=made._model_dir("m"),
        file_sha256={name: _sha(data) for name, data in FILES.items()},
        file_sizes={name: len(data) for name, data in FILES.items()})]
    for name, data in FILES.items():
        file_server.add(f"o/r/resolve/v1/{name}", data)
    return made


def _hidden(service):
    return sorted(p.name for p in Path(service.models_root).iterdir() if p.name.startswith(".") and p.name != ".downloads")


def test_an_interrupted_installation_is_not_installed_and_continues(service, file_server):
    url = "/o/r/resolve/v1/model.onnx"
    file_server.plan[url] = ["cut", "busy"]          # one retry per installation
    seen = []
    assert not service.install("m")["ok"] and service.status("m") == "missing"
    assert _hidden(service) == []
    result = service.install("m", progress=lambda done, total, text: seen.append(done / total))
    assert result["ok"] and service.status("m") == "ready"
    assert any(path == url and asked.startswith("bytes=") for path, asked in file_server.requests)
    assert seen == sorted(seen)
    assert not list((Path(service.models_root) / ".downloads").iterdir())


@pytest.mark.parametrize("step", ["validate", "swap"])
def test_a_failed_replacement_keeps_the_working_model(service, monkeypatch, step):
    assert service.install("m")["ok"]
    folder, released = Path(service.get("m").dest_dir), []
    (folder / "proof").write_text("old")
    service.register_reload_callback("m", lambda: released.append(True))
    if step == "validate":
        monkeypatch.setattr(model_dependency_service, "validate_model", lambda _spec: (False, "does not run"))
    else:
        real = os.replace
        monkeypatch.setattr(file_ops.time, "sleep", lambda _: None)
        monkeypatch.setattr(file_ops, "REPLACE_ATTEMPTS", 2)

        def locked(source, target):
            if "/.m-" in Path(source).as_posix():
                raise PermissionError(13, "in use", str(source))
            real(source, target)
        monkeypatch.setattr(file_ops.os, "replace", locked)
    result = service.install("m")
    assert not result["ok"] and result["error"] and service.status("m") == "ready"
    assert (folder / "proof").read_text() == "old" and _hidden(service) == []
    assert bool(released) == (step == "swap")          # Windows needs the files closed before a swap


def test_a_damaged_model_is_noticed(service):
    service.install("m")
    model = Path(service.get("m").dest_dir) / "model.onnx"
    model.write_bytes(FILES["model.onnx"][:100])
    assert service.status("m") == "broken"


def test_a_model_from_an_earlier_version_is_still_installed(service):
    service.install("m")
    marker = Path(service.get("m").dest_dir) / ".papyrus-model.json"
    old = json.loads(marker.read_text())
    del old["file_sizes"]
    marker.write_text(json.dumps(old))
    assert service.status("m") == "ready"


def test_startup_repairs_what_a_crash_left(service):
    service.install("m")
    folder, root = Path(service.get("m").dest_dir), Path(service.models_root)
    folder.rename(file_ops.previous_folder(str(folder)))
    old, new = root / ".m-old", root / ".m-new"
    for path in (old, new):
        path.mkdir()
    os.utime(old, (time.time() - 3 * 86400,) * 2)
    (root / "gguf").mkdir()
    assert service.status("m") == "missing"
    service.recover()
    assert service.status("m") == "ready"
    assert not old.exists() and new.exists() and (root / "gguf").exists()     # new: another window may use it


def test_cancelling_and_removing(service, file_server):
    file_server.plan["/o/r/resolve/v1/model.onnx"] = ["stall"]
    began = time.monotonic()
    result = service.install("m", cancel_check=lambda: time.monotonic() - began > 0.4)
    assert result["cancelled"] and time.monotonic() - began < 2 and service.status("m") == "missing"
    assert service.install("m")["ok"] and service.remove("m")["ok"]
    assert service.status("m") == "missing" and _hidden(service) == []


def test_the_packaged_app_can_prepare_every_downloadable_model(tmp_path, monkeypatch):
    """GLiNER needed a package the Windows program did not contain, so it could never be installed."""
    spec_file = (Path(__file__).parents[3] / "main.spec").read_text(encoding="utf-8")
    excluded = spec_file.split("excludes = [", 1)[1].split("]", 1)[0]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    for spec in ModelDependencyService(str(tmp_path))._specs:
        if spec.kind != "onnx_hf":
            continue
        for module in [*spec.runtime_modules, *spec.install_modules]:
            assert f"'{module}'" not in excluded, f"{spec.id} needs {module}, which main.spec leaves out"
        assert model_installation.ensure_runtimes(spec, lambda _m: None, lambda: False)["ok"], spec.id
