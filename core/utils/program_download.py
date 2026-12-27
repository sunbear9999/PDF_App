"""Downloading and unpacking the optional programs AI Setup installs (Piper, llama.cpp).

Every download is verified HTTPS, lands under a temporary name and is checked before use.
Nothing here imports Qt; callers run it on a background thread.
"""
from __future__ import annotations

import os
import shutil
import sys
import tarfile
import zipfile
from pathlib import PurePosixPath
from typing import Callable, Iterable, List, Optional

from core.utils.file_ops import swap_folder
from core.utils.resumable_download import SpeedMeter, download

MAX_UNPACKED_BYTES = 2 * 1024 ** 3

Progress = Callable[[str, int], None]


def download_file(url: str, destination: str, progress: Progress, *, sha256: str = "",
                  cancelled: Optional[Callable[[], bool]] = None) -> None:
    """Download to ``destination``. A partial or altered file is never left under that name."""
    meter = SpeedMeter()
    download(url, destination, sha256=sha256, cancelled=cancelled, progress=lambda done, total: progress(
        f"Downloading… {meter.text(done, total)}", int(done / total * 100) if total else 0))


def extract_program(archive: str, destination: str, program: str = "") -> None:
    """Unpack a program with everything beside it, replacing ``destination`` only when complete.

    ``program`` must be in the archive, otherwise the installed version is kept.
    Handles archives with or without a single top folder, and refuses paths outside it."""
    staging = destination.rstrip("/\\") + ".incoming"
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging)
    try:
        if zipfile.is_zipfile(archive):
            _unzip(archive, staging)
        else:
            with tarfile.open(archive) as tar:
                _check_size(member.size for member in tar.getmembers())
                tar.extractall(staging, filter="data")      # refuses absolute and parent paths
        entries = os.listdir(staging)
        root = os.path.join(staging, entries[0]) if len(entries) == 1 else staging
        if not os.path.isdir(root):
            root = staging
        if program and not os.path.isfile(os.path.join(root, program)):
            raise RuntimeError(f"The download does not contain {program}, so nothing was changed.")
        swap_folder(root, destination)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _unzip(archive: str, folder: str) -> None:
    with zipfile.ZipFile(archive) as bundle:
        _check_size(info.file_size for info in bundle.infolist())
        for info in bundle.infolist():
            path = PurePosixPath(info.filename.replace("\\", "/"))
            if path.is_absolute() or ".." in path.parts or ":" in info.filename:
                raise RuntimeError(f"Unsafe path in the archive: {info.filename}")
        bundle.extractall(folder)


def _check_size(sizes: Iterable[int]) -> None:
    if sum(sizes) > MAX_UNPACKED_BYTES:
        raise RuntimeError("The archive is unexpectedly large, so it was not unpacked.")


def executable_name(name: str) -> str:
    return name + ".exe" if sys.platform == "win32" else name


def find_program(name: str, windows_folders: Iterable[str] = ()) -> str:
    """Path of a program on PATH, or in the folders its Windows installer normally uses."""
    found = shutil.which(name)
    if found or sys.platform != "win32":
        return found or ""
    for candidate in _windows_candidates(name, windows_folders):
        if os.path.isfile(candidate):
            return candidate
    return ""


def _windows_candidates(name: str, folders: Iterable[str]) -> List[str]:
    roots = [os.environ.get(key, "") for key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
    roots.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"))
    roots.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Links"))
    return [os.path.join(root, folder, name + ".exe") for root in roots if root for folder in [*folders, ""]]
