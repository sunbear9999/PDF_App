"""
core/backends/tts_backend.py

Piper TTS binary and voice management.

All functions are synchronous and intended to run from background threads.
No Qt imports.
"""
from __future__ import annotations

import os
import platform
import shutil
import sys
from dataclasses import dataclass
from typing import Callable, List, Optional

from core.utils import app_paths, subprocess_utils as subprocess
from core.utils.program_download import download_file, executable_name, extract_program

# ---------------------------------------------------------------------------
# Voice catalog
# ---------------------------------------------------------------------------

@dataclass
class VoiceInfo:
    id: str           # e.g. "en_US-lessac-medium"
    name: str         # display name
    language: str     # "en_US", "en_GB", etc.
    quality: str      # "low", "medium", "high"
    size_mb: float
    description: str
    recommended: bool = False

    @property
    def onnx_filename(self) -> str:
        return f"{self.id}.onnx"

    @property
    def json_filename(self) -> str:
        return f"{self.id}.onnx.json"

    @property
    def hf_repo(self) -> str:
        # Voices are stored under rhasspy/piper-voices with path lang/region/name/quality/
        parts = self.id.split("-")
        # id format: lang_REGION-name-quality
        lang_region = parts[0]           # "en_US"
        lang = lang_region.split("_")[0] # "en"
        name = "-".join(parts[1:-1])     # "lessac"
        quality = parts[-1]              # "medium"
        return f"rhasspy/piper-voices/resolve/main/{lang}/{lang_region}/{name}/{quality}"


VOICE_CATALOG: List[VoiceInfo] = [
    VoiceInfo(
        id="en_US-lessac-medium",
        name="Lessac (US, Medium)",
        language="en_US",
        quality="medium",
        size_mb=63,
        description="Natural US English voice. Fast and balanced. Default.",
        recommended=True,
    ),
    VoiceInfo(
        id="en_US-libritts-high",
        name="LibriTTS (US, High)",
        language="en_US",
        quality="high",
        size_mb=240,
        description="High quality US English voice from LibriTTS dataset.",
    ),
    VoiceInfo(
        id="en_US-ryan-high",
        name="Ryan (US, High)",
        language="en_US",
        quality="high",
        size_mb=240,
        description="Crisp, clear US male voice.",
    ),
    VoiceInfo(
        id="en_GB-alan-low",
        name="Alan (GB, Low)",
        language="en_GB",
        quality="low",
        size_mb=30,
        description="British English voice. Lightweight.",
    ),
    VoiceInfo(
        id="en_GB-jenny_dioco-medium",
        name="Jenny (GB, Medium)",
        language="en_GB",
        quality="medium",
        size_mb=63,
        description="Natural British female voice.",
    ),
    VoiceInfo(
        id="en_US-amy-medium",
        name="Amy (US, Medium)",
        language="en_US",
        quality="medium",
        size_mb=63,
        description="Friendly US female voice.",
    ),
]


# ---------------------------------------------------------------------------
# Piper binary detection
# ---------------------------------------------------------------------------

def _piper_dir(user_data_dir: str = "") -> str:
    """Piper needs its libraries and speech data beside the program, so it has its own folder."""
    return os.path.join(user_data_dir or app_paths.user_data_dir(), "bin", "piper")


def _piper_binary_candidates(user_data_dir: str = "") -> List[str]:
    name = executable_name("piper")
    folders = [_piper_dir(user_data_dir), os.path.dirname(sys.executable)]
    if not app_paths.is_frozen():
        for environment in (".venv", "venv"):
            folders += [app_paths.resource(environment, "Scripts"), app_paths.resource(environment, "bin")]
    return [os.path.join(folder, name) for folder in folders]


def get_piper_binary(user_data_dir: str = "") -> Optional[str]:
    for c in _piper_binary_candidates(user_data_dir):
        if os.path.isfile(c):
            return c
    return shutil.which("piper")


def is_piper_installed(user_data_dir: str = "") -> bool:
    return get_piper_binary(user_data_dir) is not None


def get_piper_version(user_data_dir: str = "") -> Optional[str]:
    cmd = get_piper_binary(user_data_dir)
    if not cmd:
        return None
    try:
        out = subprocess.check_output([cmd, "--version"], timeout=5, stderr=subprocess.STDOUT)
        return out.decode().strip()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Piper installation
# ---------------------------------------------------------------------------

PIPER_RELEASE = "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/"
# (system, ARM processor) -> (file, SHA-256 of the tested download)
PIPER_BUILDS = {
    ("Linux", False): ("piper_linux_x86_64.tar.gz", "a50cb45f355b7af1f6d758c1b360717877ba0a398cc8cbe6d2a7a3a26e225992"),
    ("Linux", True): ("piper_linux_aarch64.tar.gz", "fea0fd2d87c54dbc7078d0f878289f404bd4d6eea6e7444a77835d1537ab88eb"),
    ("Darwin", False): ("piper_macos_x64.tar.gz", "ced85c0a3df13945b1e623b878a48fdc2854d5c485b4b67f62857cf551deaf8b"),
    ("Darwin", True): ("piper_macos_aarch64.tar.gz", "6b1eb03b3735946cb35216e063e7eebcc33a6bbf5dd96ec0217959bf1cdcb0cc"),
    ("Windows", False): ("piper_windows_amd64.zip", "f3c58906402b24f3a96d92145f58acba6d86c9b5db896d207f78dc80811efcea"),
}
PIPER_BUILDS["Windows", True] = PIPER_BUILDS["Windows", False]      # Windows on ARM runs x64 programs


def _piper_build():
    machine = platform.machine().lower()
    build = PIPER_BUILDS.get((platform.system(), "arm" in machine or "aarch" in machine))
    if build is None:
        raise RuntimeError(f"Unsupported platform: {platform.system()}")
    return build


def install_piper(progress_cb: Callable[[str, int], None], user_data_dir: str = "") -> None:
    filename, sha256 = _piper_build()
    target = _piper_dir(user_data_dir)
    archive_path = os.path.join(os.path.dirname(target), filename)

    progress_cb("Downloading Piper TTS...", 5)
    download_file(PIPER_RELEASE + filename, archive_path,
                  lambda msg, pct: progress_cb(msg, 5 + int(pct * 0.8)), sha256=sha256)
    try:
        progress_cb("Extracting Piper...", 85)
        extract_program(archive_path, target, "piper.exe" if platform.system() == "Windows" else "piper")
    finally:
        os.remove(archive_path)
    program = os.path.join(target, executable_name("piper"))
    if not os.path.isfile(program):
        raise RuntimeError("The Piper download does not contain the program.")
    if platform.system() != "Windows":
        os.chmod(program, 0o755)
    progress_cb("Piper TTS installed.", 100)


def uninstall_piper(progress_cb: Callable[[str, int], None], user_data_dir: str = "") -> None:
    """Remove the copy Papyrus installed. A Piper installed another way is left alone."""
    shutil.rmtree(_piper_dir(user_data_dir), ignore_errors=True)
    progress_cb("Piper removed.", 100)


# ---------------------------------------------------------------------------
# Voice management
# ---------------------------------------------------------------------------

def _voices_dir(user_data_dir: str = "") -> str:
    return os.path.join(user_data_dir or app_paths.user_data_dir(), "tts")


def voice_search_dirs(user_data_dir: str = "") -> List[str]:
    """Every folder that may hold voices: where they are saved now, then earlier locations."""
    dirs = [_voices_dir(user_data_dir), os.path.join(os.path.expanduser("~"), ".papyrus", "tts"),
            app_paths.resource("models"), os.path.join(os.getcwd(), "models")]
    unique = {os.path.normcase(os.path.abspath(d)): d for d in reversed(dirs) if os.path.isdir(d)}
    return [d for d in dirs if unique.get(os.path.normcase(os.path.abspath(d))) is d]


def find_voice(voice_file: str, user_data_dir: str = "") -> str:
    """Full path of a voice given its path or file name; "" when it is not installed."""
    if os.path.isabs(voice_file):
        return voice_file if os.path.isfile(voice_file) else ""
    for folder in voice_search_dirs(user_data_dir):
        if os.path.isfile(os.path.join(folder, voice_file)):
            return os.path.join(folder, voice_file)
    return ""


def list_installed_voices(user_data_dir: str = "") -> List[VoiceInfo]:
    seen: set = set()
    results: List[VoiceInfo] = []
    for directory in voice_search_dirs(user_data_dir):
        if not os.path.isdir(directory):
            continue
        for fname in os.listdir(directory):
            if not fname.endswith(".onnx"):
                continue
            voice_id = fname[:-5]  # strip .onnx
            if voice_id in seen:
                continue
            seen.add(voice_id)
            size_mb = round(os.path.getsize(os.path.join(directory, fname)) / (1024 ** 2), 1)
            catalog_entry = next((v for v in VOICE_CATALOG if v.id == voice_id), None)
            if catalog_entry:
                results.append(catalog_entry)
            else:
                results.append(VoiceInfo(
                    id=voice_id,
                    name=voice_id.replace("_", " ").replace("-", " ").title(),
                    language=voice_id.split("-")[0] if "-" in voice_id else "unknown",
                    quality="",
                    size_mb=size_mb,
                    description="",
                ))
    return results


def pull_voice(voice_id: str, progress_cb: Callable[[str, int], None], user_data_dir: str = "") -> None:
    voice = next((v for v in VOICE_CATALOG if v.id == voice_id), None)
    if not voice:
        raise ValueError(f"Unknown voice: {voice_id}")

    vd = _voices_dir(user_data_dir)
    os.makedirs(vd, exist_ok=True)

    base_url = f"https://huggingface.co/{voice.hf_repo}"
    for i, fname in enumerate([voice.json_filename, voice.onnx_filename]):
        url = f"{base_url}/{fname}"
        dest = os.path.join(vd, fname)
        if not os.path.exists(dest):
            progress_cb(f"Downloading {fname}...", i * 50)
            download_file(url, dest, lambda msg, pct: progress_cb(msg, i * 50 + pct // 2))

    progress_cb(f"{voice.name} ready.", 100)


def remove_voice(voice_id: str, user_data_dir: str = "") -> None:
    vd = _voices_dir(user_data_dir)
    for fname in [f"{voice_id}.onnx", f"{voice_id}.onnx.json"]:
        path = os.path.join(vd, fname)
        if os.path.exists(path):
            os.remove(path)
