"""Application log. A windowed Windows app has no console: ``sys.stdout`` is None there,
which crashes libraries that write to it (uvicorn, tqdm) and loses every message."""
from __future__ import annotations

import faulthandler
import logging
import os
import sys
import threading
import time

LOG_NAME = "papyrus.log"
CRASH_NAME = "native_crash.log"
MAX_LOG_BYTES = 2 * 1024 * 1024
KEPT_LOGS = 3
_state: dict = {}


def _rotate(path: str) -> None:
    try:
        if not os.path.exists(path) or os.path.getsize(path) <= MAX_LOG_BYTES:
            return
        for index in range(KEPT_LOGS - 1, 0, -1):
            if os.path.exists(f"{path}.{index}"):
                os.replace(f"{path}.{index}", f"{path}.{index + 1}")
        os.replace(path, f"{path}.1")
    except OSError:
        pass


class LogStream:
    """Text stream that writes to the log file and, when there is one, the console."""

    encoding, errors = "utf-8", "replace"

    def __init__(self, path: str, console=None):
        self._path, self._console = path, console
        self._lock = threading.Lock()
        self._file = open(path, "a", encoding="utf-8", errors="replace", buffering=1)

    def write(self, text) -> int:
        text = str(text)
        with self._lock:
            try:
                self._file.write(text)
                if self._file.tell() > MAX_LOG_BYTES:
                    self._file.close()
                    _rotate(self._path)
                    self._file = open(self._path, "a", encoding="utf-8", errors="replace", buffering=1)
            except (OSError, ValueError):
                pass
        if self._console is not None:
            try:
                self._console.write(text)
            except UnicodeEncodeError:
                name = getattr(self._console, "encoding", None) or "ascii"
                self._console.write(text.encode(name, "replace").decode(name))
            except (OSError, ValueError):
                pass
        return len(text)

    def flush(self) -> None:
        for stream in (self._file, self._console):
            try:
                if stream is not None:
                    stream.flush()
            except (OSError, ValueError):
                pass

    def isatty(self) -> bool:
        return bool(self._console is not None and self._console.isatty())

    def fileno(self) -> int:
        return (self._console or self._file).fileno()

    def writable(self) -> bool:
        return True


def setup(logs_dir: str) -> str:
    """Send output, logging and native crashes to ``logs_dir``. Safe to call twice."""
    if _state:
        return _state["path"]
    os.makedirs(logs_dir, exist_ok=True)
    path = os.path.join(logs_dir, LOG_NAME)
    _rotate(path)
    sys.stdout = LogStream(path, sys.stdout)
    sys.stderr = LogStream(path, sys.stderr)
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    crash_path = os.path.join(logs_dir, CRASH_NAME)
    _rotate(crash_path)
    crash = open(crash_path, "a", encoding="utf-8")
    faulthandler.enable(crash)
    _state.update(path=path, crash=crash)
    from core.version import __version__
    print(f"[Startup] Papyrus {__version__} on {sys.platform} at {time.strftime('%Y-%m-%d %H:%M:%S')}")
    return path
