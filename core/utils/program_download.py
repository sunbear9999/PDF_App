"""Downloading and unpacking the optional programs AI Setup installs (Piper, llama.cpp).

Every download is verified HTTPS, lands under a temporary name and is checked before use.
Nothing here imports Qt; callers run it on a background thread.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tarfile
import zipfile
from pathlib import PurePosixPath
from typing import Callable, Iterable, List, Optional

import requests

CHUNK_BYTES = 1024 * 256
CONNECT_READ_TIMEOUT = (30, 300)
MAX_UNPACKED_BYTES = 2 * 1024 ** 3
MIN_FREE_BYTES = 200 * 1024 ** 2

Progress = Callable[[str, int], None]


def download_file(url: str, destination: str, progress: Progress, *, sha256: str = "",
                  cancelled: Optional[Callable[[], bool]] = None) -> None:
    """Download to ``destination``. A partial or altered file is never left under that name."""
    if not url.lower().startswith("https://"):
        raise ValueError("Programs are only downloaded over HTTPS.")
    folder = os.path.dirname(os.path.abspath(destination))
    os.makedirs(folder, exist_ok=True)
    partial, digest = destination + ".part", hashlib.sha256()
    try:
        with requests.get(url, stream=True, timeout=CONNECT_READ_TIMEOUT) as response:
            response.raise_for_status()
            total = int(response.headers.get("content-length") or 0)
            if shutil.disk_usage(folder).free < total + MIN_FREE_BYTES:
                raise OSError(f"Not enough free disk space in {folder}.")
            done = 0
            with open(partial, "wb") as out:
                for chunk in response.iter_content(chunk_size=CHUNK_BYTES):
                    if cancelled is not None and cancelled():
                        raise RuntimeError("Cancelled")
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    progress(f"Downloading... {done // (1024 * 1024)} MB", int(done / total * 100) if total else 0)
        if total and done != total:
            raise OSError("The download stopped before it was complete. Try again.")
        if sha256 and digest.hexdigest() != sha256.lower():
            raise RuntimeError("The downloaded file is not the expected one, so it was not installed.")
        os.replace(partial, destination)
    finally:
        if os.path.exists(partial):
            os.remove(partial)


def extract_program(archive: str, destination: str) -> None:
    """Unpack a program with everything beside it, replacing ``destination`` only when complete.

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
        if os.path.isfile(destination):          # an earlier version saved the bare program here
            os.remove(destination)
        shutil.rmtree(destination, ignore_errors=True)
        if os.path.exists(destination):
            raise OSError(f"{destination} is in use. Close the program and try again.")
        os.replace(root, destination)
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
