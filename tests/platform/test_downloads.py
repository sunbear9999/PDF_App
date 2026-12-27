"""Downloads survive bad connections, stop at once, and never leave a wrong file behind."""
import hashlib
import os
import sys
import threading
import time

import pytest

from core.utils import file_ops, resumable_download, subprocess_utils
from core.utils.cancellation import OperationCancelled, cancel_scope, is_cancelled
from core.utils.resumable_download import DownloadError, download

DATA = os.urandom(900_000)
SHA = hashlib.sha256(DATA).hexdigest()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(resumable_download, "RETRY_WAITS_S", (0.01, 0.01))
    monkeypatch.setattr(resumable_download, "STALL_SECONDS", 0.5)


@pytest.mark.parametrize("problem", ["cut", "stall", "silent", "busy"])
def test_an_interrupted_download_continues(tmp_path, file_server, problem):
    url, seen = file_server.add("m.bin", DATA, problem), []
    target = tmp_path / "m.bin"
    assert download(url, str(target), sha256=SHA, progress=lambda done, total: seen.append((done, total))) == SHA
    assert target.read_bytes() == DATA and seen[-1] == (len(DATA), len(DATA))
    if problem in ("cut", "stall"):
        assert file_server.requests[1][1].startswith("bytes=")      # it did not start again
    assert [p.name for p in tmp_path.iterdir()] == ["m.bin"]


@pytest.mark.parametrize("problem", ["stall", "silent"])
def test_cancel_works_while_the_server_says_nothing(tmp_path, file_server, monkeypatch, problem):
    monkeypatch.setattr(resumable_download, "STALL_SECONDS", 60)
    stop, url = threading.Event(), file_server.add("m.bin", DATA, problem)
    threading.Timer(0.5, stop.set).start()
    began = time.monotonic()
    with pytest.raises(OperationCancelled), cancel_scope(stop.is_set):
        download(url, str(tmp_path / "m.bin"), sha256=SHA)
    assert time.monotonic() - began < 2
    assert list(tmp_path.iterdir()) == []


def test_kept_data_is_used_by_the_next_attempt(tmp_path, file_server):
    url = file_server.add("m.bin", DATA, *["cut"] + ["busy"] * 5)
    with pytest.raises(DownloadError, match="busy or not working"):
        download(url, str(tmp_path / "m.bin"), sha256=SHA, keep_partial=True)
    kept = (tmp_path / "m.bin.part").stat().st_size
    assert kept > 0 and not (tmp_path / "m.bin").exists()
    file_server.plan["/m.bin"] = []
    file_server.requests.clear()
    download(url, str(tmp_path / "m.bin"), sha256=SHA, keep_partial=True)
    assert file_server.requests == [("/m.bin", f"bytes={kept}-")]


def test_altered_or_foreign_data_is_never_installed(tmp_path, file_server):
    target = tmp_path / "m.bin"
    target.write_bytes(b"the version that works")
    with pytest.raises(DownloadError, match="not the expected one"):
        download(file_server.add("m.bin", b"altered"), str(target), sha256=SHA)
    (tmp_path / "m.bin.part").write_bytes(b"from another file")
    with pytest.raises(DownloadError, match="not the expected one"):
        download(file_server.add("m.bin", DATA), str(target), sha256=SHA, keep_partial=True)
    assert target.read_bytes() == b"the version that works" and not (tmp_path / "m.bin.part").exists()
    download(file_server.add("m.bin", DATA), str(target), sha256=SHA, keep_partial=True)
    assert target.read_bytes() == DATA


def test_a_server_that_cannot_continue_starts_again(tmp_path, file_server):
    url = file_server.add("m.bin", DATA, "cut", "ignore-range")
    download(url, str(tmp_path / "m.bin"), sha256=SHA)
    assert (tmp_path / "m.bin").read_bytes() == DATA


def test_clear_refusals_and_unsafe_addresses(tmp_path, file_server, monkeypatch):
    with pytest.raises(DownloadError, match="error 404"):
        download(file_server.add("other", b"") + "-missing", str(tmp_path / "m"))
    assert len(file_server.requests) == 1                           # no pointless retries
    for url in ("http://example.org/x", "file:///etc/hostname"):
        with pytest.raises(ValueError, match="HTTPS"):
            download(url, str(tmp_path / "m"))
    monkeypatch.setattr(resumable_download.shutil, "disk_usage", lambda _: type("U", (), {"free": 10})())
    with pytest.raises(DownloadError, match="disk space"):
        download(file_server.add("m.bin", DATA), str(tmp_path / "m"))


def test_a_folder_swap_keeps_the_old_version_when_it_fails(tmp_path, monkeypatch):
    old, new = tmp_path / "model", tmp_path / "incoming"
    for folder, text in ((old, "old"), (new, "new")):
        folder.mkdir()
        (folder / "f").write_text(text)
    real = os.replace

    def locked(source, destination):
        if os.fspath(source) == str(new):
            raise PermissionError("open in another program")
        real(source, destination)
    monkeypatch.setattr(file_ops.os, "replace", locked)
    with pytest.raises(file_ops.FileInUseError):
        file_ops.swap_folder(str(new), str(old), sleep=lambda _: None)
    assert (old / "f").read_text() == "old" and (new / "f").read_text() == "new"
    monkeypatch.setattr(file_ops.os, "replace", real)
    file_ops.swap_folder(str(new), str(old))
    assert (old / "f").read_text() == "new" and sorted(p.name for p in tmp_path.iterdir()) == ["model"]
    # Papyrus was closed between the two moves.
    old.rename(file_ops.previous_folder(str(old)))
    assert file_ops.restore_interrupted_swap(str(old)) and (old / "f").read_text() == "new"


def test_cancelling_a_program_stops_what_it_started(tmp_path):
    import psutil
    note = tmp_path / "child"
    code = ("import subprocess,sys,time;"
            "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
            f"open({str(note)!r},'w').write(str(p.pid));time.sleep(60)")
    result = subprocess_utils.run_cancellable([sys.executable, "-c", code],
                                              cancelled=lambda: note.exists() and note.read_text() != "")
    assert result.cancelled and not result.still_running and not result.ok
    child = int(note.read_text())
    assert not psutil.pid_exists(child) or psutil.Process(child).status() == psutil.STATUS_ZOMBIE


def test_a_program_that_may_not_be_stopped_is_reported(monkeypatch):
    import psutil
    process = subprocess_utils.popen([sys.executable, "-c", "import time;time.sleep(60)"])

    def denied(_self):
        raise psutil.AccessDenied()
    with monkeypatch.context() as patch:
        patch.setattr(psutil.Process, "terminate", denied)
        patch.setattr(psutil.Process, "kill", denied)
        patch.setattr(subprocess_utils, "STOP_WAIT_S", 0.2)
        assert subprocess_utils.stop_tree(process) == [process.pid]
    assert subprocess_utils.stop_tree(process) == []


def test_the_cancel_check_reaches_nested_calls():
    assert not is_cancelled()
    with cancel_scope(lambda: True):
        assert is_cancelled() and is_cancelled(lambda: False)
    assert not is_cancelled() and is_cancelled(lambda: True)
