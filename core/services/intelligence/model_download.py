"""Fetching the pinned files of a local model into a staging folder.

Finished and unfinished files wait in ``.downloads`` under their checksum, so an interrupted
installation continues where it stopped and a failed one does not download everything again.
"""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Any, Callable, Dict, List

from core.models.model_dependency_models import ModelDependencySpec
from core.utils.resumable_download import MIN_FREE_BYTES, DownloadError, SpeedMeter, download

DOWNLOADS = ".downloads"
OLD_CACHE = ".download-cache"           # written by versions that used huggingface_hub
KEEP_UNFINISHED_DAYS = 14
STAGING_IN_USE_S = 86400               # another Papyrus window may be installing
HOST = "https://huggingface.co"
TRANSFORM_SPACE_FACTOR = 1.2            # room for a converted copy beside the download

Progress = Callable[[int, int, str], None]


def file_url(repo: str, revision: str, path: str) -> str:
    return f"{HOST}/{repo}/resolve/{revision or 'main'}/{path}"


def fetch_model(spec: ModelDependencySpec, root: Path, staging: Path, log, progress: Progress,
                cancelled: Callable[[], bool]) -> None:
    """Place every file of ``spec`` in ``staging``. Raises DownloadError or OperationCancelled."""
    waiting = root / DOWNLOADS
    waiting.mkdir(parents=True, exist_ok=True)
    total = sum(spec.file_sizes.values())
    _require_space(spec, root, waiting, total)
    before, meter = 0, SpeedMeter()
    for name, candidates in spec.hf_files.items():
        cached = waiting / (spec.file_sha256.get(name) or f"{spec.id}-{name.replace('/', '-')}")

        def report(done: int, size: int, start=before) -> None:
            whole = total or size
            progress(start + done, whole, f"Downloading {meter.text(start + done, whole)}")

        size = spec.file_sizes.get(name, 0)
        if not _complete(cached, size):
            _first_available(spec, name, candidates, cached, report, log, cancelled)
        _place(cached, staging / name)
        before += size


def forget_downloads(spec: ModelDependencySpec, root: Path) -> None:
    """The model is installed: its waiting copies are no longer needed."""
    for name in spec.hf_files:
        (root / DOWNLOADS / (spec.file_sha256.get(name) or f"{spec.id}-{name.replace('/', '-')}")).unlink(missing_ok=True)


def clean_leftovers(root: Path, model_ids: List[str]) -> None:
    """Remove what an interrupted installation or an earlier version left behind."""
    if not root.is_dir():
        return
    shutil.rmtree(root / OLD_CACHE, ignore_errors=True)
    for entry in root.iterdir():
        staged = any(entry.name.startswith(f".{model_id}-") for model_id in model_ids)
        if staged and entry.is_dir() and time.time() - entry.stat().st_mtime > STAGING_IN_USE_S:
            shutil.rmtree(entry, ignore_errors=True)
    oldest = time.time() - KEEP_UNFINISHED_DAYS * 86400
    for path in (root / DOWNLOADS).glob("*"):
        if path.is_file() and path.stat().st_mtime < oldest:
            path.unlink(missing_ok=True)


def _first_available(spec, name, candidates, target: Path, report, log, cancelled) -> None:
    paths = candidates if isinstance(candidates, (list, tuple)) else [candidates]
    sha = spec.file_sha256.get(name, "")
    for position, path in enumerate(paths, 1):
        url = file_url(spec.hf_repo, spec.hf_revision, path)
        log(f"Downloading {url}")
        try:
            download(url, str(target), sha256=sha, size=spec.file_sizes.get(name, 0), keep_partial=bool(sha),
                     progress=report, cancelled=cancelled)
            return
        except DownloadError as exc:
            log(str(exc))
            if position == len(paths):
                raise


def _complete(path: Path, size: int) -> bool:
    """Files here were verified when they got this name; the installer checks them again."""
    return path.is_file() and (not size or path.stat().st_size == size)


def _place(source: Path, target: Path) -> None:
    """Link instead of copying, so a large model does not need its size twice."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, target)
    except OSError:                         # a drive without links
        shutil.copyfile(source, target)


def _require_space(spec, root: Path, waiting: Path, total: int) -> None:
    present = sum(path.stat().st_size for path in waiting.glob("*")
                  if path.name.removesuffix(".part") in set(spec.file_sha256.values()))
    needed = max(0, total - present) + (int(total * TRANSFORM_SPACE_FACTOR) if spec.transform else 0) + MIN_FREE_BYTES
    free = shutil.disk_usage(root).free
    if free < needed:
        raise DownloadError(f"There is not enough free disk space: {needed / 1e9:.1f} GB are needed and "
                            f"{free / 1e9:.1f} GB are free.")


def installed_sizes(folder: Path, names) -> Dict[str, Any]:
    return {name: (folder / name).stat().st_size for name in names if (folder / name).is_file()}
