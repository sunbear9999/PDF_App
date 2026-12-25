"""One Papyrus at a time per project file, on every platform."""
from __future__ import annotations

import os

from PySide6.QtCore import QLockFile

SUFFIX = ".lock"


class ProjectLock:
    """Holds ``<project>.lock`` while a project is open. A lock left by a crash is ignored:
    Qt checks whether the process that wrote it still runs."""

    def __init__(self) -> None:
        self._lock = None
        self._path = ""

    def switch_to(self, project_path: str) -> str:
        """Lock ``project_path`` and let go of the previous project. Returns "" or the reason."""
        path = os.path.abspath(project_path) + SUFFIX
        if self._lock is not None and os.path.normcase(path) == os.path.normcase(self._path):
            return ""
        lock = QLockFile(path)
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            if lock.error() == QLockFile.LockError.LockFailedError:
                return self._explain(lock, path)
            # A read-only folder cannot hold a lock file; opening still has to work.
            print(f"[Project] No lock file for {os.path.basename(project_path)}: {lock.error()}")
            lock = None
        self.release()
        self._lock, self._path = lock, path if lock is not None else ""
        return ""

    def release(self) -> None:
        if self._lock is not None:
            self._lock.unlock()
        self._lock, self._path = None, ""

    @staticmethod
    def _explain(lock: QLockFile, path: str) -> str:
        info = lock.getLockInfo()
        host = info[2] if len(info) > 2 and info[2] else ""
        where = f" on {host}" if host else ""
        return (f"This project is already open in another Papyrus window{where}. Close it there first. "
                f"If Papyrus is not running there, delete the file “{os.path.basename(path)}” "
                "next to the project.")
