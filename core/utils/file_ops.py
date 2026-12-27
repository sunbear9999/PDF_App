"""Replacing files safely when another program (or a virus scanner) may hold them open."""
from __future__ import annotations

import errno
import ntpath
import os
import shutil
import time
from pathlib import PurePath, PurePosixPath, PureWindowsPath

REPLACE_ATTEMPTS = 8
FIRST_DELAY_S = 0.02            # doubles each time: about 2.5 s in total


class FileInUseError(OSError):
    """The destination could not be replaced; it still holds its previous, complete contents."""


def atomic_replace(source: str, destination: str, *, attempts: int = REPLACE_ATTEMPTS,
                   sleep=time.sleep) -> None:
    """Move ``source`` over ``destination`` in one step, retrying short-lived locks.

    Never falls back to writing into ``destination``: a crash halfway would destroy it.
    On failure both files are left as they are and :class:`FileInUseError` is raised."""
    delay = FIRST_DELAY_S
    for attempt in range(1, attempts + 1):
        try:
            os.replace(source, destination)
            return
        except PermissionError as exc:
            if attempt == attempts:
                raise FileInUseError(
                    f"{os.path.basename(destination)} is open in another program or is read-only.") from exc
            sleep(delay)
            delay *= 2


PREVIOUS_SUFFIX = ".previous"


def previous_folder(destination: str) -> str:
    folder, name = os.path.split(os.path.abspath(destination))
    return os.path.join(folder, f".{name}{PREVIOUS_SUFFIX}")


def swap_folder(incoming: str, destination: str, **retry) -> None:
    """Put a complete folder in place of ``destination``; the old one returns if that fails.

    Windows refuses to move a folder while a file in it is open, so nothing is deleted first."""
    previous = previous_folder(destination)
    restore_interrupted_swap(destination)
    _discard(previous)
    os.makedirs(os.path.dirname(previous), exist_ok=True)
    had_old = os.path.lexists(destination)
    if had_old:
        atomic_replace(destination, previous, **retry)
    try:
        atomic_replace(incoming, destination, **retry)
    except OSError:
        if had_old and not os.path.lexists(destination):
            atomic_replace(previous, destination, **retry)
        raise
    _discard(previous)


def restore_interrupted_swap(destination: str) -> bool:
    """Bring the old folder back when Papyrus was closed in the middle of a swap."""
    previous = previous_folder(destination)
    if os.path.lexists(previous) and not os.path.lexists(destination):
        os.replace(previous, destination)
        return True
    return False


def _discard(path: str) -> None:
    if os.path.isfile(path):            # an earlier version kept a bare program here
        os.remove(path)
    else:
        shutil.rmtree(path, ignore_errors=True)


def display_name(path: str) -> str:
    """File name of a path written on any operating system."""
    return str(path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def file_error_reason(exc: Exception, path: str) -> str:
    """A file problem in the user's terms, with what to do next."""
    name = display_name(path)
    if isinstance(exc, FileNotFoundError):
        return f"“{name}” was not found. It may have been moved, renamed or be on a drive that is not connected."
    if isinstance(exc, PermissionError):
        return (f"“{name}” cannot be opened or changed. It may be open in another program, read-only, "
                "or in a folder you may not write to.")
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return "The disk is full. Free some space and try again."
    return f"“{name}”: {exc}"


def canonical_source_path(path: str, *, windows: bool | None = None) -> str:
    """One spelling per file: Windows accepts ``C:/a``, ``c:\\a`` and ``C:\\a`` for the same document.

    Paths are returned unchanged on Linux and macOS, where spelling is significant."""
    if not path or not (os.name == "nt" if windows is None else windows):
        return path
    normal = ntpath.normpath(path)
    return normal[0].upper() + normal[1:] if normal[1:2] == ":" else normal


def same_path_key(path: str, *, windows: bool | None = None) -> str:
    """Key under which two spellings of one file are equal (Windows ignores letter case)."""
    windows = os.name == "nt" if windows is None else windows
    return canonical_source_path(path, windows=True).casefold() if path and windows else path


def pure_path(path: str) -> PurePath:
    """Read a path written on any operating system."""
    text = str(path or "")
    foreign = text[1:3] in {":\\", ":/"} or text.startswith("\\\\")
    return PureWindowsPath(text) if foreign else PurePosixPath(text)
