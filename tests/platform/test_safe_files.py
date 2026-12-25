"""A locked, damaged or unwritable file must never cost the user their work."""
import os
import subprocess
import sys

import fitz
import pytest

from core.project_manager import ProjectManager
from core.services.project import document_saver
from core.utils import file_ops
from core.utils.file_ops import FileInUseError, atomic_replace, display_name, file_error_reason


@pytest.fixture
def notices(monkeypatch):
    shown = []
    monkeypatch.setattr(document_saver, "notify", lambda text, level="info", **k: shown.append((level, text)))
    return shown


def _pdf(path, text="original"):
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), text)
    doc.save(str(path))
    doc.close()
    return str(path)


def _text(path):
    with fitz.open(path) as doc:
        return "".join(page.get_text() for page in doc)


def test_replace_waits_for_a_short_lock(tmp_path, monkeypatch):
    new, old = tmp_path / "new", tmp_path / "old"
    new.write_text("new"), old.write_text("old")
    real, calls = os.replace, []

    def locked_twice(source, target):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("in use")
        real(source, target)
    monkeypatch.setattr(file_ops.os, "replace", locked_twice)
    atomic_replace(str(new), str(old), sleep=lambda _s: None)
    assert old.read_text() == "new"


def test_replace_never_touches_a_file_that_stays_locked(tmp_path, monkeypatch):
    new, old = tmp_path / "new", tmp_path / "old"
    new.write_text("new"), old.write_text("old")

    def locked(*_a):
        raise PermissionError("in use")
    monkeypatch.setattr(file_ops.os, "replace", locked)
    with pytest.raises(FileInUseError):
        atomic_replace(str(new), str(old), sleep=lambda _s: None)
    assert (old.read_text(), new.read_text()) == ("old", "new")


def test_highlights_survive_when_the_pdf_is_open_elsewhere(tmp_path, monkeypatch, notices):
    path = _pdf(tmp_path / "paper.pdf")
    pm = ProjectManager()
    pm.get_doc(path)[0].insert_text((72, 100), "my note")
    pm.mark_dirty(path)

    def locked(*_a, **_k):
        raise FileInUseError("paper.pdf is open in another program or is read-only.")
    with monkeypatch.context() as patch:
        patch.setattr(document_saver, "atomic_replace", locked)
        pm.save_all_docs()
    recovery = document_saver.recovery_path(path)
    assert _text(path).strip() == "original"
    assert "my note" in _text(recovery)
    assert path in pm.dirty_docs and "my note" in pm.get_doc(path)[0].get_text()
    assert notices and "paper (unsaved changes).pdf" in notices[0][1]

    pm.save_all_docs()                       # the other program was closed
    assert "my note" in _text(path)
    assert path not in pm.dirty_docs and not os.path.exists(recovery)


def test_a_failed_write_keeps_the_open_document(tmp_path, monkeypatch, notices):
    path = _pdf(tmp_path / "paper.pdf")
    pm = ProjectManager()
    doc = pm.get_doc(path)
    doc[0].insert_text((72, 100), "my note")
    pm.mark_dirty(path)
    monkeypatch.setattr(document_saver, "write_back", lambda *_a: (_ for _ in ()).throw(OSError("disk full")))
    pm.save_all_docs()
    assert pm.open_docs[path] is doc and not doc.is_closed and path in pm.dirty_docs
    assert notices[0][0] == "error"


def test_a_file_that_is_not_a_project_does_not_close_the_open_one(tmp_path):
    pm = ProjectManager()
    good, bad = tmp_path / "good.pdfproj", tmp_path / "bad.pdfproj"
    assert pm.create_project(str(good)) is True
    bad.write_bytes(b"not a project at all")
    assert pm.load_project(str(bad)) is False
    assert "not a Papyrus project" in pm.last_error
    assert pm.project_filepath == str(good) and pm.get_metadata("project_name") == "good"
    assert bad.read_bytes() == b"not a project at all"


def test_a_damaged_database_is_refused(tmp_path):
    pm = ProjectManager()
    bad = tmp_path / "bad.pdfproj"
    bad.write_bytes(b"SQLite format 3\0" + b"\xff" * 5000)
    assert pm.load_project(str(bad)) is False and "damaged" in pm.last_error


def test_missing_and_unwritable_projects_say_why(tmp_path):
    pm = ProjectManager()
    assert pm.load_project(str(tmp_path / "gone.pdfproj")) is False
    assert "was not found" in pm.last_error
    assert pm.create_project(str(tmp_path / "no-such-folder" / "x.pdfproj")) is False
    assert pm.last_error


def test_an_old_json_project_is_kept_after_conversion(tmp_path):
    path = tmp_path / "old.pdfproj"
    path.write_text('{"pdfs": ["/a/Größe.pdf"], "workspace_data": {}}', encoding="utf-8")
    pm = ProjectManager()
    assert pm.load_project(str(path)) is True
    assert pm.pdfs == ["/a/Größe.pdf"]
    assert (tmp_path / "old.pdfproj.old.json").exists()


@pytest.mark.parametrize("path, name", [
    (r"C:\Users\Ana\My papers\Treaty.pdf", "Treaty.pdf"), ("/home/ana/Treaty.pdf", "Treaty.pdf"),
    (r"\\server\share\a.pdf", "a.pdf"), ("", ""), ("C:/x/b.pdf", "b.pdf")])
def test_file_names_from_any_system(path, name):
    assert display_name(path) == name


def test_file_problems_are_explained():
    assert "another program" in file_error_reason(PermissionError(13, "x"), r"C:\a\b.pdf")
    assert "disk is full" in file_error_reason(OSError(28, "x"), "a")


LOCK_HOLDER = """
import sys, time
from core.services.project.project_lock import ProjectLock
lock = ProjectLock(); print(repr(lock.switch_to(sys.argv[1])), flush=True); sys.stdin.readline()
"""


def test_a_second_papyrus_is_told_and_a_crash_does_not_block(tmp_path):
    from core.services.project.project_lock import ProjectLock
    project = str(tmp_path / "p.pdfproj")
    other = subprocess.Popen([sys.executable, "-c", LOCK_HOLDER, project], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True, env={**os.environ, "PYTHONPATH": os.getcwd()})
    assert other.stdout.readline().strip() == "''"
    mine = ProjectLock()
    assert "already open" in mine.switch_to(project)
    other.kill()                             # a crash leaves the lock file behind
    other.wait()
    assert os.path.exists(project + ".lock")
    assert mine.switch_to(project) == ""
    mine.release()
    assert not os.path.exists(project + ".lock")
