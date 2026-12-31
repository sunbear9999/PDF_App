"""
core/backends/ollama_backend.py

Ollama backend specification factory.

All management callables (install, pull_model, etc.) run synchronously inside
background threads — they must NOT import Qt or use Qt objects.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import tempfile
import time
from typing import Callable, Iterator, List, Optional

import requests

from core.registries.llm_backend_registry import BackendSpec, ModelInfo
from core.utils import subprocess_utils as subprocess
from core.utils.cancellation import InstallerStillRunning, OperationCancelled, is_cancelled, read_ahead
from core.utils.local_services import ollama_base_url
from core.utils.program_download import download_file
from core.utils.resumable_download import SpeedMeter

# ---------------------------------------------------------------------------
# Catalog — curated list of downloadable models
# ---------------------------------------------------------------------------

OLLAMA_CATALOG: List[ModelInfo] = [
    # Embedding (required for RAG)
    ModelInfo(
        id="nomic-embed-text",
        name="Nomic Embed Text",
        size_gb=0.27,
        description="Required for document search and RAG. Small and fast.",
        tags=["embedding"],
        recommended=True,
        requires_vram_gb=0.3,
    ),
    # Chat — small
    ModelInfo(
        id="qwen2.5:0.5b",
        name="Qwen 2.5 0.5B",
        size_gb=0.4,
        description="Very small helper model for labels, JSON repair, simple planning, and cheap background work.",
        tags=["chat"],
        recommended=True,
        requires_vram_gb=0.7,
    ),
    ModelInfo(
        id="llama3.2:1b",
        name="Llama 3.2 1B",
        size_gb=1.3,
        description="Tiny general-purpose helper model for low-memory systems.",
        tags=["chat"],
        recommended=True,
        requires_vram_gb=1.5,
    ),
    ModelInfo(
        id="llama3.2:3b",
        name="Llama 3.2 3B",
        size_gb=2.0,
        description="Fast, lightweight chat model. Great for lower-end hardware.",
        tags=["chat"],
        recommended=True,
        requires_vram_gb=2.5,
    ),
    ModelInfo(
        id="qwen2.5:3b",
        name="Qwen 2.5 3B",
        size_gb=1.9,
        description="Compact multilingual model with strong instruction following.",
        tags=["chat"],
        requires_vram_gb=2.5,
    ),
    # Chat — medium
    ModelInfo(
        id="llama3.1:8b",
        name="Llama 3.1 8B",
        size_gb=4.9,
        description="Balanced quality and speed for computers with 16 GB of memory or more.",
        tags=["chat"],
        recommended=True,
        requires_vram_gb=6.0,
    ),
    ModelInfo(
        id="mistral:7b",
        name="Mistral 7B",
        size_gb=4.4,
        description="High-quality open model, excellent for analysis tasks.",
        tags=["chat"],
        requires_vram_gb=5.0,
    ),
    ModelInfo(
        id="qwen2.5:7b",
        name="Qwen 2.5 7B",
        size_gb=4.7,
        description="Strong multilingual reasoning and instruction following.",
        tags=["chat"],
        requires_vram_gb=5.5,
    ),
    ModelInfo(
        id="gemma4:e2b",
        name="Gemma 4 E2B",
        size_gb=4.6,
        description="Google's smallest Gemma 4 model. Good answers for its size; also reads images.",
        tags=["chat", "vision"],
        recommended=True,
        requires_vram_gb=5.0,
    ),
    ModelInfo(
        id="gemma4:12b",
        name="Gemma 4 12B",
        size_gb=8.0,
        description="Google's mid-size Gemma 4 model with strong instruction following.",
        tags=["chat"],
        requires_vram_gb=8.0,
    ),
    ModelInfo(
        id="gemma2:9b",
        name="Gemma 2 9B",
        size_gb=5.4,
        description="Google's efficient open model with excellent benchmarks.",
        tags=["chat"],
        requires_vram_gb=7.0,
    ),
    # Chat — large
    ModelInfo(
        id="llama3.1:70b",
        name="Llama 3.1 70B",
        size_gb=42.5,
        description="Highest quality. Requires 48 GB+ VRAM or slow CPU inference.",
        tags=["chat"],
        requires_vram_gb=48.0,
    ),
    # Vision
    ModelInfo(
        id="llava:7b",
        name="LLaVA 7B",
        size_gb=4.7,
        description="Vision-language model for image understanding.",
        tags=["chat", "vision"],
        requires_vram_gb=6.0,
    ),
    ModelInfo(
        id="llava:13b",
        name="LLaVA 13B",
        size_gb=8.0,
        description="Higher quality vision-language model.",
        tags=["chat", "vision"],
        requires_vram_gb=10.0,
    ),
]

_API_BASE = f"{ollama_base_url()}/api"
WINDOWS_SETUP_URL = "https://ollama.com/download/OllamaSetup.exe"
MANUAL_DOWNLOAD_PAGE = "https://ollama.com/download"
# Ollama's Windows setup is made with Inno Setup, which ignores the more common "/S".
SILENT_SETUP = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
LINUX_SCRIPT_URL = "https://ollama.com/install.sh"
LINUX_PATHS = ("/usr/local/bin/ollama", "/usr/bin/ollama", "/usr/local/lib/ollama")
LINUX_COMMAND = "curl -fsSL https://ollama.com/install.sh | sh"
INSTALLER_TIMEOUT_S = 60 * 60           # on Linux this includes a download of more than 1 GB
PULL_STALL_SECONDS = 600                # Ollama is silent while it checks a large model

# ---------------------------------------------------------------------------
# Detection helpers
# ---------------------------------------------------------------------------

def _ollama_cmd() -> Optional[str]:
    cmd = shutil.which("ollama")
    if cmd:
        return cmd
    win_path = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe")
    if os.path.exists(win_path):
        return win_path
    return None


def _is_installed() -> bool:
    return _ollama_cmd() is not None


def _get_version() -> Optional[str]:
    cmd = _ollama_cmd()
    if not cmd:
        return None
    try:
        out = subprocess.check_output([cmd, "--version"], timeout=5, stderr=subprocess.DEVNULL)
        return out.decode().strip().replace("ollama version is ", "").strip()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Installation
# ---------------------------------------------------------------------------

def _install(progress_cb: Callable[[str, int], None]) -> None:
    sys_platform = platform.system()
    progress_cb("Checking system...", 5)

    if sys_platform == "Linux":
        _install_linux(progress_cb)

    elif sys_platform == "Darwin":
        progress_cb("Downloading Ollama for macOS...", 10)
        pkg_path = "/tmp/ollama-macos.zip"
        download_file(
            "https://ollama.com/download/Ollama-darwin.zip",
            pkg_path,
            lambda msg, pct: progress_cb(msg, 10 + int(pct * 0.7)),
        )
        progress_cb("Installing Ollama...", 80)
        subprocess.run(["unzip", "-o", pkg_path, "-d", "/Applications/"], check=True, timeout=60)
        subprocess.run(["ln", "-sf", "/Applications/Ollama.app/Contents/Resources/ollama", "/usr/local/bin/ollama"], timeout=10)

    elif sys_platform == "Windows":
        _install_windows(progress_cb)

    else:
        raise RuntimeError(f"Unsupported platform: {sys_platform}")

    # Wait for server to become available after install
    progress_cb("Starting Ollama service...", 90)
    _ensure_server_running()
    progress_cb("Ollama installed successfully.", 100)


def _install_linux(progress_cb: Callable[[str, int], None]) -> None:
    """Ollama's own script needs administrator rights; the desktop asks for the password, not Papyrus."""
    elevate, shell = shutil.which("pkexec"), shutil.which("sh")
    if not elevate or not shell:
        raise RuntimeError(f"Papyrus cannot ask for administrator rights here. Open a terminal and run:\n{LINUX_COMMAND}")
    with tempfile.TemporaryDirectory(prefix="papyrus-ollama-") as folder:
        script = os.path.join(folder, "install.sh")
        download_file(LINUX_SCRIPT_URL, script, lambda msg, pct: progress_cb(msg, 5))
        progress_cb("Installing Ollama. Your system asks for your password; the download then takes a few minutes.", 20)
        _run_installer([elevate, shell, script], LINUX_COMMAND)


def _install_windows(progress_cb: Callable[[str, int], None]) -> None:
    progress_cb("Downloading Ollama installer for Windows...", 10)
    with tempfile.TemporaryDirectory(prefix="papyrus-ollama-", ignore_cleanup_errors=True) as folder:
        setup = os.path.join(folder, "OllamaSetup.exe")
        download_file(WINDOWS_SETUP_URL, setup, lambda msg, pct: progress_cb(msg, 10 + int(pct * 0.7)))
        _require_ollama_signature(setup)
        progress_cb("Running Ollama's installer...", 80)
        _run_installer([setup, *SILENT_SETUP], "")
    if not _is_installed():
        raise RuntimeError(f"Ollama was not found after its installer ran. Install it from {MANUAL_DOWNLOAD_PAGE}.")


def _run_installer(command: List[str], by_hand: str) -> None:
    """Run Ollama's installer until it ends or the user cancels."""
    advice = f"Open a terminal and run:\n{by_hand}" if by_hand else \
        f"Install it yourself from {MANUAL_DOWNLOAD_PAGE}, then return here."
    try:
        result = subprocess.run_cancellable(command, cancelled=is_cancelled, timeout=INSTALLER_TIMEOUT_S)
    except OSError as exc:
        raise RuntimeError(f"Ollama's installer could not be started ({exc}). {advice}") from exc
    if result.still_running:
        raise InstallerStillRunning("Ollama's installer", result.still_running)
    if result.cancelled:
        raise OperationCancelled("Canceled. Ollama's installer was stopped before it finished; "
                                 "press Install to run it again.")
    if not result.ok:
        reason = "took too long" if result.timed_out else (result.output[-1500:] or f"code {result.returncode}")
        raise RuntimeError(f"Ollama's installer did not finish ({reason}). {advice}")


def _require_ollama_signature(setup: str) -> None:
    """Only run the download when Windows confirms it was signed by Ollama and not altered."""
    script = ("$s = Get-AuthenticodeSignature -LiteralPath $env:PAPYRUS_SETUP; "
              "\"$($s.Status)|$($s.SignerCertificate.Subject)\"")
    try:
        answer = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                env={**os.environ, "PAPYRUS_SETUP": setup}, capture_output=True, text=True,
                                timeout=60).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        answer = str(exc)
    status, _, subject = answer.partition("|")
    if status != "Valid" or "ollama" not in subject.lower():
        raise RuntimeError("Windows could not confirm that the installer comes from Ollama, so it was not run. "
                           f"Install Ollama from {MANUAL_DOWNLOAD_PAGE}, then return here.")


def _server_answers() -> bool:
    try:
        requests.get(f"{ollama_base_url()}/", timeout=2)
        return True
    except requests.RequestException:
        return False


def _ensure_server_running() -> None:
    cmd = _ollama_cmd()
    if not cmd or _server_answers():
        return
    try:
        subprocess.popen([cmd, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        print(f"[Ollama] Could not start the server: {exc}")
        return
    for _ in range(10):
        time.sleep(2)
        if _server_answers():
            return


def _uninstall(progress_cb: Callable[[str, int], None]) -> None:
    progress_cb("Uninstalling Ollama...", 10)
    sys_platform = platform.system()
    if sys_platform == "Linux":
        _run_installer([shutil.which("pkexec") or "sudo", "rm", "-rf", *LINUX_PATHS], "sudo rm -rf " + " ".join(LINUX_PATHS))
    elif sys_platform == "Darwin":
        subprocess.run(["rm", "-rf", "/Applications/Ollama.app", "/usr/local/bin/ollama"], timeout=15)
    elif sys_platform == "Windows":
        prog = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\unins000.exe")
        if not os.path.exists(prog):
            raise RuntimeError("Remove Ollama in Windows Settings → Apps → Installed apps.")
        subprocess.run([prog, *SILENT_SETUP], check=True, timeout=15 * 60)
    progress_cb("Ollama removed.", 100)


# ---------------------------------------------------------------------------
# Model management
# ---------------------------------------------------------------------------

_KNOWN_TAGS: dict = {}


def _model_tags(name: str, digest: str, listed: List[str]) -> List[str]:
    """What the model can do, as Ollama reports it; the catalog's tags with an older Ollama."""
    key = (name, digest)
    if key not in _KNOWN_TAGS:
        try:
            response = requests.post(f"{_API_BASE}/show", json={"model": name}, timeout=5)
            can = set(response.json().get("capabilities") or []) if response.status_code == 200 else set()
        except (requests.RequestException, ValueError):
            can = set()
        if not can:
            return listed
        _KNOWN_TAGS[key] = [tag for tag, word in (("chat", "completion"), ("embedding", "embedding"),
                                                  ("vision", "vision")) if word in can]
    return _KNOWN_TAGS[key]


def _list_installed_models() -> List[ModelInfo]:
    try:
        resp = requests.get(f"{_API_BASE}/tags", timeout=5)
        if resp.status_code == 200:
            results = []
            for m in resp.json().get("models", []):
                name = m["name"]
                size_bytes = m.get("size", 0)
                size_gb = round(size_bytes / (1024 ** 3), 2)
                catalog_entry = next((c for c in OLLAMA_CATALOG if c.id == name or c.id == name.split(":")[0]), None)
                tags = _model_tags(name, m.get("digest", ""), catalog_entry.tags if catalog_entry else ["chat"])
                results.append(ModelInfo(
                    id=name,
                    name=catalog_entry.name if catalog_entry else name,
                    size_gb=size_gb,
                    description=catalog_entry.description if catalog_entry else "",
                    tags=tags,
                ))
            return results
    except Exception:
        pass
    return []


def installed_digest(model: str) -> str:
    """Ollama's fingerprint of an installed model; empty when it is not installed or Ollama does not answer."""
    from core.services.intelligence.embedding_identity import same_model
    try:
        listed = requests.get(f"{_API_BASE}/tags", timeout=3).json().get("models") or []
    except (requests.RequestException, ValueError):
        return ""
    return next((str(item.get("digest") or "") for item in listed if same_model(item.get("name"), model)), "")


def _pull_model(model_id: str, progress_cb: Callable[[str, int], None]) -> None:
    progress_cb(f"Starting download of {model_id}...", 0)
    _ensure_server_running()
    meter, finished = SpeedMeter(), False
    try:
        for data in read_ahead(lambda: _pull_events(model_id), stall_seconds=PULL_STALL_SECONDS):
            if data.get("error"):
                raise RuntimeError(str(data["error"]))
            status, total, done = data.get("status", ""), data.get("total", 0), data.get("completed", 0)
            finished = status == "success"
            text = f"Downloading {model_id}: {meter.text(done, total)}" if total else status.capitalize()
            progress_cb(text or f"Downloading {model_id}...", int(done / total * 100) if total else 0)
    except OperationCancelled:
        raise OperationCancelled("Canceled. Ollama keeps what it already downloaded and continues from there next time.")
    except Exception as exc:
        raise RuntimeError(f"Ollama could not download {model_id}: {exc}") from exc
    if not finished:
        raise RuntimeError(f"Ollama stopped before {model_id} was complete. Try again; it continues where it stopped.")
    progress_cb(f"{model_id} ready.", 100)


def _pull_events(model_id: str) -> Iterator[dict]:
    """Ollama's own reports. Closing the connection is what makes Ollama stop downloading."""
    with requests.post(f"{_API_BASE}/pull", json={"name": model_id, "stream": True}, stream=True,
                       timeout=(15, PULL_STALL_SECONDS)) as response:
        if response.status_code != 200:
            raise RuntimeError(response.text[:500])
        for line in response.iter_lines():
            try:
                yield json.loads(line) if line else {}
            except json.JSONDecodeError:
                continue


def _remove_model(model_id: str) -> None:
    try:
        requests.delete(f"{_API_BASE}/delete", json={"name": model_id}, timeout=15)
    except Exception as exc:
        raise RuntimeError(f"Failed to remove {model_id}: {exc}") from exc


# ---------------------------------------------------------------------------
# Shared download helper
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def make_ollama_backend_spec() -> BackendSpec:
    from core.llm_manager import OllamaProvider

    return BackendSpec(
        id="ollama",
        name="Ollama",
        description=(
            "The easiest way to run local AI models. Recommended for most users. "
            "Supports chat, vision, and embedding models."
        ),
        homepage_url="https://ollama.com",
        is_installed=_is_installed,
        get_version=_get_version,
        install=_install,
        uninstall=_uninstall,
        list_installed_models=_list_installed_models,
        catalog=OLLAMA_CATALOG,
        pull_model=_pull_model,
        remove_model=_remove_model,
        create_provider=lambda: OllamaProvider(),
        sort_order=0,
        install_notes=(
            "Ollama runs as a background service and manages models for you.\n"
            "Next: download at least one embedding model (nomic-embed-text) and one chat model below.\n"
            "If Ollama doesn't start automatically, run 'ollama serve' in a terminal."
        ),
    )
