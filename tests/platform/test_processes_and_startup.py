"""Behaviour of the packaged, console-less app, simulated on any system."""
import re
import subprocess
import sys
from pathlib import Path

import pytest

from core.utils import subprocess_utils

ROOT = Path(__file__).resolve().parents[2]
SOURCES = [path for folder in ("core", "gui", "plugins", "web") for path in (ROOT / folder).rglob("*.py")
           if "node_modules" not in path.parts]


def test_programs_are_started_only_through_the_shared_helper():
    direct = [str(path.relative_to(ROOT)) for path in SOURCES
              if path.name != "subprocess_utils.py"
              and re.search(r"^\s*(import subprocess\b|from subprocess import|os\.system\(|.*os\.popen\()",
                            path.read_text(encoding="utf-8"), re.M)]
    assert direct == []


def test_certificate_checks_are_never_switched_off():
    pattern = re.compile(r"_create_unverified_context|verify\s*=\s*False|CERT_NONE")
    assert [str(p) for p in SOURCES if pattern.search(p.read_text(encoding="utf-8"))] == []


def test_text_files_name_their_encoding():
    """Windows would otherwise use the local code page."""
    pattern = re.compile(r"""(?<![.\w])open\([^()\n]*(?:\([^()]*\)[^()\n]*)*,\s*["'][rwa]t?\+?["']\s*\)""")
    found = [f"{p.relative_to(ROOT)}: {m.group(0)}" for p in SOURCES
             for m in pattern.finditer(p.read_text(encoding="utf-8"))]
    assert found == []


def test_windows_children_get_no_console_window(monkeypatch):
    seen = {}
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kwargs: seen.update(kwargs))
    subprocess_utils.run(["tool"], text=True)
    assert seen["creationflags"] & 0x08000000
    assert seen["encoding"] == "utf-8" and seen["errors"] == "replace" and seen["timeout"]


def test_packaged_linux_app_does_not_pass_on_its_library_path(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/bundle")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/lib/original")
    assert subprocess_utils._prepare({})["env"]["LD_LIBRARY_PATH"] == "/usr/lib/original"


def test_packaged_app_never_starts_itself_to_install_python_packages(monkeypatch, tmp_path):
    from core.services.intelligence import model_installation
    from core.services.intelligence.model_dependency_service import ModelDependencyService
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(model_installation.subprocess, "popen",
                        lambda *a, **k: pytest.fail("a process was started"))
    service = ModelDependencyService(str(tmp_path))
    result = service.install("spacy_md")
    assert result["ok"] is False and "not available" in result["error"]
    offered = {row["id"] for row in service.list_dependencies(probe=False)}
    assert "spacy_md" not in offered and "whisper_small" in offered


NO_CONSOLE = """
import sys, os
sys.stdout = sys.stderr = None
from core.utils import log_setup
log_setup.setup(sys.argv[1])
print("a message with an arrow →")
from tqdm import tqdm
list(tqdm([1, 2]))
import uvicorn
from fastapi import FastAPI
uvicorn.Config(FastAPI(), log_level="warning", use_colors=False)
sys.stdout.flush()
open(os.path.join(sys.argv[1], "done"), "w", encoding="utf-8").close()
"""


def test_downloads_and_web_server_work_without_a_console(tmp_path):
    result = subprocess.run([sys.executable, "-c", NO_CONSOLE, str(tmp_path)], cwd=ROOT, timeout=60,
                            capture_output=True, text=True)
    assert (tmp_path / "done").exists(), result.stderr
    assert "→" in (tmp_path / "papyrus.log").read_text(encoding="utf-8")


def test_web_server_does_not_ask_for_console_colours():
    assert "use_colors=False" in (ROOT / "web" / "server" / "runtime.py").read_text(encoding="utf-8")


def test_pdf_worker_starts_before_the_interface_is_imported(tmp_path):
    html, pdf = tmp_path / "in.html", tmp_path / "out ü.pdf"
    html.write_text("<p>Log</p>", encoding="utf-8")
    code = ("import sys, runpy; sys.argv = ['main.py', '--run-pdf-worker', %r, %r]\n"
            "try:\n    runpy.run_path('main.py', run_name='__main__')\nexcept SystemExit as e:\n"
            "    assert not e.code, e.code\n"
            "assert 'gui.main_window' not in sys.modules and 'core.papyrus_core' not in sys.modules"
            % (str(html), str(pdf)))
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, timeout=60, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert pdf.read_bytes().startswith(b"%PDF")
