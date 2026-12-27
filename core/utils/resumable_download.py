"""One verified way to download a file: resumable, cancellable, and never left half finished.

Data is written to a ``.part`` file and gets its real name only when it is complete and its
SHA-256 is right. A broken or silent connection is retried from where it stopped. No Qt here.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
from dataclasses import dataclass
from typing import Callable, Dict, Iterator, Optional
from urllib.parse import urlsplit

import requests

from core.utils.cancellation import CancelCheck, TransferStalled, pause, raise_if_cancelled, read_ahead
from core.utils.file_ops import atomic_replace

CHUNK_BYTES = 256 * 1024
CONNECT_TIMEOUT_S = 20
READ_TIMEOUT_S = 30             # ends the helper thread; the caller stops waiting on its own
STALL_SECONDS = 30
RETRY_WAITS_S = (1, 3, 8, 15)   # tries in a row that bring nothing new
MAX_TRIES = 60                  # in total, however much each one brings
MIN_FREE_BYTES = 200 * 1024 ** 2
PROGRESS_EVERY_S = 0.25
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}

ByteProgress = Callable[[int, int], None]       # (bytes so far, total or 0)


class DownloadError(RuntimeError):
    """A download that cannot be completed, described for the user."""


class _TryAgain(Exception):
    pass


@dataclass
class _Start:
    offset: int             # where the server's data begins
    total: int
    etag: str
    sha256: str


def download(url: str, destination: str, *, sha256: str = "", size: int = 0, partial: str = "",
             keep_partial: bool = False, progress: Optional[ByteProgress] = None,
             cancelled: Optional[CancelCheck] = None) -> str:
    """Download to ``destination`` and return the SHA-256 of what was saved.

    ``keep_partial`` leaves unfinished data for the next call; use it only with ``sha256``,
    because only a known checksum proves that both halves belong to the same file."""
    if keep_partial and not sha256:
        raise ValueError("Unfinished data can only be kept when the checksum is known.")
    _require_safe(url)
    partial = partial or destination + ".part"
    os.makedirs(os.path.dirname(os.path.abspath(destination)), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(partial)), exist_ok=True)
    finished = False
    try:
        if not keep_partial:
            _remove(partial)
        expected = _fetch_all(url, partial, size, progress or (lambda *_: None), cancelled)
        digest = file_sha256(partial, cancelled)
        wanted = (sha256 or expected).lower()
        if wanted and digest != wanted:
            _remove(partial)
            raise DownloadError("The downloaded file is not the expected one, so it was not installed. Try again.")
        atomic_replace(partial, destination)
        finished = True
        return digest
    finally:
        if not finished and not keep_partial:
            _remove(partial)


def _fetch_all(url, partial, size, progress, cancelled) -> str:
    """Fill ``partial`` completely, continuing after interruptions. Returns the server's checksum."""
    etag, failures, reason = "", 0, ""
    for _ in range(MAX_TRIES):
        before = _size(partial)
        if size and before == size:
            return ""
        try:
            start = _fetch(url, partial, before, etag, size, progress, cancelled)
            return start.sha256
        except _TryAgain as exc:
            reason = str(exc)
            etag = getattr(exc, "etag", "") or etag
        failures = 1 if _size(partial) > before else failures + 1
        if failures > len(RETRY_WAITS_S):
            break
        pause(RETRY_WAITS_S[failures - 1], cancelled)
    raise DownloadError(reason or "The download could not be completed.")


def _fetch(url, partial, offset, etag, size, progress, cancelled) -> _Start:
    start: Optional[_Start] = None
    done, reported = offset, 0.0
    out = None
    try:
        for item in read_ahead(lambda: _stream(url, offset, etag), stall_seconds=STALL_SECONDS, cancelled=cancelled):
            if start is None:
                start, done = item, item.offset
                if size and start.total and start.total != size:
                    raise DownloadError("The file offered for download is not the expected one. Papyrus may need an update.")
                _require_space(partial, start.total - start.offset)
                out = open(partial, "r+b" if start.offset else "wb")
                out.seek(start.offset)
                out.truncate()
            else:
                out.write(item)
                done += len(item)
            if time.monotonic() - reported >= PROGRESS_EVERY_S:
                reported = time.monotonic()
                progress(done, start.total or size)
        progress(done, start.total or size)
        if start.total and done < start.total:
            raise _retry("The download stopped before it was complete.", start.etag)
        return start
    except TransferStalled as exc:
        raise _retry(f"{_host(url)} stopped responding.", start.etag if start else "") from exc
    except requests.exceptions.SSLError as exc:
        raise DownloadError(f"A secure connection to {_host(url)} could not be made ({exc}).") from exc
    except requests.RequestException as exc:
        raise _retry(f"Papyrus could not reach {_host(url)}. Check your internet connection.",
                     start.etag if start else "") from exc
    finally:
        if out is not None:
            out.close()


def _stream(url: str, offset: int, etag: str) -> Iterator:
    """First the facts about the file, then its bytes. Runs on the helper thread."""
    headers: Dict[str, str] = {"Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
        if etag:
            headers["If-Range"] = etag
    with requests.get(url, stream=True, headers=headers, timeout=(CONNECT_TIMEOUT_S, READ_TIMEOUT_S)) as response:
        _require_safe(response.url)
        if response.status_code == 416:         # what is on disk does not fit this file: start again
            yield from _stream(url, 0, "")
            return
        _check_status(response, url)
        yield _facts(response, offset)
        yield from response.iter_content(CHUNK_BYTES)


def _facts(response, asked: int) -> _Start:
    length = int(response.headers.get("content-length") or 0)
    match = re.match(r"bytes (\d+)-\d*/(\d+)", response.headers.get("content-range", ""))
    if response.status_code == 206 and match and int(match.group(1)) == asked:
        offset, total = asked, int(match.group(2))
    elif response.status_code == 206:
        raise DownloadError("The server sent the wrong part of the file. Try again.")
    else:
        offset, total = 0, length
    # Hugging Face names the checksum of large files on its first answer, before redirecting.
    linked = next((value for value in (step.headers.get("x-linked-etag", "").strip('W/"').lower()
                                       for step in [*response.history, response]) if _SHA256.match(value)), "")
    return _Start(offset, total, response.headers.get("etag", ""), linked)


def _check_status(response, url: str) -> None:
    code = response.status_code
    if code in (200, 206):
        return
    if code in (408, 425, 429) or code >= 500:
        raise _TryAgain(f"{_host(url)} is busy or not working at the moment (error {code}). Try again later.")
    raise DownloadError(f"{_host(url)} refused the download (error {code}). The file may have been moved or removed.")


def _retry(message: str, etag: str) -> _TryAgain:
    error = _TryAgain(message)
    error.etag = etag if not etag.startswith("W/") else ""
    return error


def _require_safe(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in _LOOPBACK):
        raise ValueError("Papyrus only downloads over HTTPS.")


def _require_space(path: str, needed: int) -> None:
    folder = os.path.dirname(os.path.abspath(path))
    free = shutil.disk_usage(folder).free
    if free < needed + MIN_FREE_BYTES:
        raise DownloadError(f"There is not enough free disk space in {folder}: {_mb(needed + MIN_FREE_BYTES)} MB "
                            f"are needed and {_mb(free)} MB are free.")


def file_sha256(path: str, cancelled: Optional[CancelCheck] = None) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(1024 * 1024):
            raise_if_cancelled(cancelled)
            digest.update(chunk)
    return digest.hexdigest()


class SpeedMeter:
    """Turns byte counts into "120 of 419 MB, 3.1 MB/s"."""

    WINDOW_S = 5.0

    def __init__(self) -> None:
        self._points: list = []

    def text(self, done: int, total: int) -> str:
        now = time.monotonic()
        self._points = [p for p in self._points if now - p[0] <= self.WINDOW_S and p[1] <= done] + [(now, done)]
        seconds, amount = now - self._points[0][0], done - self._points[0][1]
        size = f"{_mb(done)} of {_mb(total)} MB" if total else f"{_mb(done)} MB"
        return f"{size}, {amount / seconds / 1e6:.1f} MB/s" if seconds >= 1 else size


def _mb(count: int) -> int:
    return int(max(0, count) / 1e6 + 0.5)


def _host(url: str) -> str:
    return urlsplit(url).hostname or "the server"


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
