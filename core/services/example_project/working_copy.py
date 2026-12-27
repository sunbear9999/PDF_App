"""Editable copies of the bundled example. The bundle itself is only ever read.

Every copy is an ordinary project in a folder of its own, under the user's Papyrus data.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Optional

from core.services.example_project import files
from core.services.example_project.bundle import (
    ARCHIVE, ASSETS_SUFFIX, MANIFEST, MARK_KEY, ExampleBundle, ExampleError, is_intact,
)
from core.services.packs.archive_safety import ArchiveLimits, UnsafeArchiveError, extract_member, open_validated_archive
from core.utils.file_ops import atomic_replace, canonical_source_path, file_error_reason, pure_path, same_path_key

_MIB = 1024 * 1024
# Indexes hold long runs of zeros, so they shrink more than the documents a pack may contain.
LIMITS = ArchiveLimits(max_member_bytes=512 * _MIB, max_total_uncompressed_bytes=1024 * _MIB, max_compression_ratio=1100.0)
ATTEMPTS = 1000


def copies(root: Path, opened: Optional[Path] = None) -> list[Path]:
    """Project files of earlier copies, the last used first. ``opened`` is the project Papyrus has open:
    it is not read here, because a second connection to an open project is not safe."""
    found = [path for path in Path(root).glob("*/*.pdfproj")
             if path.is_file() and (_same(path, opened) or files.mark_of(path))]
    return sorted(found, key=_last_used, reverse=True)


def _same(path: Path, other: Optional[Path]) -> bool:
    return other is not None and same_path_key(str(path.resolve())) == same_path_key(str(Path(other).resolve()))


def _last_used(path: Path) -> float:
    """SQLite writes to the file beside the project first."""
    return max(item.stat().st_mtime for item in (path, Path(f"{path}-wal")) if item.exists())


def make_copy(bundle: ExampleBundle, root: Path) -> Path:
    """Unpack a fresh copy and return its project file. A failure leaves nothing behind."""
    if not is_intact(bundle):
        raise ExampleError("The example project that came with Papyrus is damaged. Installing Papyrus again repairs it.")
    root = Path(root)
    staging = None
    try:
        root.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".preparing-", dir=root))
        _unpack(bundle, staging)
        return _publish(bundle, staging, root)
    except (UnsafeArchiveError, zipfile.BadZipFile) as exc:
        raise ExampleError(f"The example project that came with Papyrus cannot be unpacked: {exc}") from exc
    except OSError as exc:
        raise ExampleError(file_error_reason(exc, str(root))) from exc
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)


def _unpack(bundle: ExampleBundle, staging: Path) -> None:
    with open_validated_archive(bundle.folder / ARCHIVE, limits=LIMITS) as archive:
        for member in archive.infolist():
            if not member.is_dir() and member.filename != MANIFEST:
                extract_member(archive, member, staging, member.filename, limits=LIMITS)
    if not (staging / bundle.project_file).is_file():
        raise ExampleError("The example project that came with Papyrus is incomplete.")


def _publish(bundle: ExampleBundle, staging: Path, root: Path) -> Path:
    stem = bundle.project_file[:-len(".pdfproj")]
    for number in range(1, ATTEMPTS):
        folder = root / (stem if number == 1 else f"{stem} ({number})")
        if os.path.lexists(folder):
            continue
        project = folder / bundle.project_file
        _adopt(staging / bundle.project_file, project, bundle)
        atomic_replace(str(staging), str(folder))
        return project
    raise ExampleError(f"There are too many copies of the example in {root}.")


def _adopt(staged: Path, final: Path, bundle: ExampleBundle) -> None:
    """Link the documents to where this copy will be, and mark it as a copy of the example."""
    def new_path(old: str) -> Optional[str]:
        parts = pure_path(old).parts
        start = next((i for i, part in enumerate(parts) if part.endswith(f".pdfproj{ASSETS_SUFFIX}")), None)
        if start is None:
            return None                     # a record of a document the author took out
        if not Path(f"{staged}{ASSETS_SUFFIX}", *parts[start + 1:]).is_file():
            raise ExampleError("A document of the example project is missing from this version of Papyrus.")
        return canonical_source_path(str(Path(f"{final}{ASSETS_SUFFIX}", *parts[start + 1:])))

    with files.closed_project(staged, write=True) as conn:
        files.move_sources(conn, new_path)
        files.set_metadata(conn, MARK_KEY, json.dumps({**bundle.mark, "made": time.strftime("%Y-%m-%d %H:%M")}))
        files.set_metadata(conn, "project_folder", str(final.parent))


def set_aside(project: Path) -> Path:
    """Keep an old copy, with everything the user did in it, under a dated name."""
    folder = Path(project).parent
    stamp = time.strftime("%Y-%m-%d %H.%M")
    for number in range(1, ATTEMPTS):
        kept = folder.with_name(f"{folder.name} - kept {stamp}" + (f" ({number})" if number > 1 else ""))
        if not os.path.lexists(kept):
            atomic_replace(str(folder), str(kept))
            return kept
    raise ExampleError(f"There are too many kept copies in {folder.parent}.")
