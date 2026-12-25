"""Writing an annotated PDF back to disk without ever leaving a damaged original.

The new version is written beside the original, our own handles are closed (Windows refuses to
replace a file that is open), and it is then moved into place in one step. If another program
holds the original, the new version is kept as ``<name> (unsaved changes).pdf``.
"""
from __future__ import annotations

import os

from core.services.notifications import notify
from core.utils.file_ops import FileInUseError, atomic_replace

RECOVERY_SUFFIX = " (unsaved changes)"


def recovery_path(path: str) -> str:
    stem, extension = os.path.splitext(path)
    return f"{stem}{RECOVERY_SUFFIX}{extension}"


def write_back(doc, path: str, temporary: str) -> str:
    """Save ``doc`` over ``path`` and close it. Returns the file that now holds the changes:
    ``path`` itself, or the recovery copy when the original is locked. Raises if nothing
    could be written; ``doc`` is then still open and unchanged."""
    try:
        doc.save(temporary)
    except Exception:
        if os.path.exists(temporary):
            os.remove(temporary)
        raise
    doc.close()
    recovery = recovery_path(path)
    try:
        atomic_replace(temporary, path)
    except FileInUseError as exc:
        try:
            os.replace(temporary, recovery)
        except OSError:
            recovery = temporary
        notify(f"{exc} Your changes are safe in “{os.path.basename(recovery)}”. Close the other program "
               "and save again to update the original.", "warning",
               title="Could not update the PDF", key=f"pdf_locked.{path}")
        return recovery
    if os.path.exists(recovery):
        try:
            os.remove(recovery)          # its changes are now in the original
        except OSError:
            pass
    return path


def report_failure(path: str, exc: Exception) -> None:
    print(f"[Save] {path}: {exc}")
    notify(f"“{os.path.basename(path)}” could not be saved: {exc}. The original file was not changed; "
           "your highlights are still in the project.", "error",
           title="Could not save the PDF", key=f"pdf_save_failed.{path}")
