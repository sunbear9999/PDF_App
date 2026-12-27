"""Projects and documents that move between folders, drives and operating systems."""
import hashlib
import os
import shutil

import pytest

from core.db import source_paths
from core.events.event_bus import EventBus
from core.project_manager import ProjectManager
from core.services.extraction import block_source_snapshot
from core.services.extraction.document_extraction_service import _BLOCK_PIPELINE_VERSION
from core.services.extraction.extraction_cache import ExtractionCache
from core.services.project import source_relink_service as relink
from core.utils.file_ops import canonical_source_path, display_name, pure_path, same_path_key


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def pm(tmp_path):
    folder = tmp_path / "home"
    folder.mkdir()
    manager = ProjectManager()
    assert manager.create_project(str(folder / "p.pdfproj"))
    yield manager
    manager._conn.close()


@pytest.fixture
def service(pm, qapp):
    service = relink.SourceRelinkService(pm, EventBus.get_instance())
    yield service
    EventBus.get_instance().project_loaded.disconnect(service._on_loaded)


def _add(pm, path, text="contents", record_hash=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    metadata = {"sha256": hashlib.sha256(text.encode()).hexdigest()} if record_hash else {}
    assert pm.add_source(str(path), "txt", metadata)
    return str(path)


def _move_project(pm, target):
    pm._conn.close()
    old = os.path.dirname(pm.project_filepath)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(old, target)
    assert pm.load_project(str(target / "p.pdfproj"))


def test_windows_spellings_of_one_file_are_one_source():
    spell = lambda p: canonical_source_path(p, windows=True)
    assert spell("c:/Users/Zoë/a b.pdf") == "C:\\Users\\Zoë\\a b.pdf" == spell("C:\\Users\\Zoë\\x\\..\\a b.pdf")
    assert spell("//server/share/a.pdf") == "\\\\server\\share\\a.pdf"
    assert same_path_key("C:/A.PDF", windows=True) == same_path_key("c:\\a.pdf", windows=True)
    assert canonical_source_path("/home/A//b.pdf", windows=False) == "/home/A//b.pdf"
    assert same_path_key("/A.pdf", windows=False) != same_path_key("/a.pdf", windows=False)


def test_paths_from_the_other_system_can_be_read():
    assert pure_path("C:\\Users\\me\\a.pdf").parts[-2:] == ("me", "a.pdf")
    assert pure_path("/home/me/a.pdf").parts[-2:] == ("me", "a.pdf")
    assert display_name("C:\\Users\\me\\a.pdf") == "a.pdf"


def test_moved_project_reconnects_documents_beside_it(pm, service, tmp_path):
    old = _add(pm, tmp_path / "home" / "papers" / "a.txt")
    source_id = pm.get_source_record_by_path(old)["id"]
    _move_project(pm, tmp_path / "other place" / "Zoë")
    assert service.check_project() == {"reconnected": 1, "missing": 0}
    record = pm.list_sources()[0]
    assert record["path"] == str(tmp_path / "other place" / "Zoë" / "papers" / "a.txt")
    assert record["id"] == source_id
    assert os.path.exists(pm.project_filepath + relink.BACKUP_SUFFIX)


def test_a_moved_document_is_still_one_source_after_reopening(pm, service, tmp_path):
    _add(pm, tmp_path / "home" / "papers" / "a.txt")
    entity = pm.list_source_entities()[0].id
    _move_project(pm, tmp_path / "elsewhere")
    assert service.check_project()["reconnected"] == 1
    project = pm.project_filepath
    pm._conn.close()
    assert pm.load_project(project)
    assert [source.id for source in pm.list_source_entities()] == [entity]


def test_documents_above_the_project_are_found_at_the_same_relative_place(pm, service, tmp_path):
    _add(pm, tmp_path / "home" / "x.txt")
    shutil.move(tmp_path / "home" / "x.txt", tmp_path / "x.txt")
    pm.relink_source(str(tmp_path / "home" / "x.txt"), str(tmp_path / "x.txt"))
    service.check_project()                                     # remembers the project's folder
    _move_project(pm, tmp_path / "new" / "home")
    shutil.move(tmp_path / "x.txt", tmp_path / "new" / "x.txt")
    assert service.check_project()["reconnected"] == 1


@pytest.mark.parametrize("root", ["C:\\Users\\Zoë\\p.pdfproj_assets\\", "/home/zoe/p.pdfproj_assets/"])
def test_project_owned_files_reconnect_from_either_system(pm, service, tmp_path, root):
    slash = "\\" if "\\" in root else "/"
    asset = tmp_path / "home" / "p.pdfproj_assets" / "sources" / "ab" / "abcd" / "scan.txt"
    recorded = root + slash.join(("sources", "ab", "abcd", "scan.txt"))
    _add(pm, asset, record_hash=False)
    pm._conn.execute("UPDATE sources SET path = ?", (recorded,))
    pm._conn.commit()
    assert service.check_project()["reconnected"] == 1
    assert pm.list_sources()[0]["path"] == str(asset)


def test_same_name_alone_is_never_applied_by_itself(pm, service, tmp_path):
    old = _add(pm, tmp_path / "gone" / "a.txt", record_hash=False)
    os.remove(old)
    (tmp_path / "home" / "a.txt").write_text("another document", encoding="utf-8")
    assert service.check_project() == {"reconnected": 0, "missing": 1}
    assert [p.match for p in service.search(str(tmp_path / "home"))] == [relink.UNKNOWN]
    assert pm.list_sources()[0]["path"] == old


def test_search_prefers_the_file_with_the_same_contents(pm, service, tmp_path):
    old = _add(pm, tmp_path / "gone" / "a.txt")
    os.remove(old)
    for folder, text in (("one", "different"), ("two", "contents"), ("zzz", "different again")):
        (tmp_path / "found" / folder).mkdir(parents=True)
        (tmp_path / "found" / folder / "A.TXT").write_text(text, encoding="utf-8")
    [proposal] = service.search(str(tmp_path / "found"))
    assert proposal.match == relink.SAME and "two" in proposal.new_path
    assert service.search(str(tmp_path / "found"), cancel_check=lambda: True) == []


def test_a_file_already_in_the_project_is_not_used_twice(pm, service, tmp_path):
    old = _add(pm, tmp_path / "gone" / "a.txt")
    other = _add(pm, tmp_path / "home" / "b.txt")
    os.remove(old)
    assert service.apply([(old, other)]) == []
    assert {s["path"] for s in pm.list_sources()} == {old, other}


def test_a_new_file_at_the_old_place_is_a_new_source(pm, tmp_path):
    old = _add(pm, tmp_path / "home" / "a.txt")
    moved = tmp_path / "home" / "moved.txt"
    shutil.move(old, moved)
    assert pm.relink_source(old, str(moved))
    first = pm.get_source_entity_by_path(str(moved)).id
    _add(pm, tmp_path / "home" / "a.txt", "something else")
    assert {s["path"] for s in pm.list_sources()} == {old, str(moved)}
    assert pm.get_source_entity_by_path(old).id != first == pm.get_source_entity_by_path(str(moved)).id


def test_extracted_text_stays_valid_after_a_move(pm, tmp_path):
    old = _add(pm, tmp_path / "home" / "a.txt")
    blocks = [{"block_id": f"{old}_p0_b0", "doc_id": old, "page_num": 0, "block_type": "paragraph", "exact_text": "Hi",
               "normalized_text": "Hi", "section_path": [], "extractor_name": "t",
               "extractor_version": _BLOCK_PIPELINE_VERSION}]
    cache = ExtractionCache(pm)
    cache.set_blocks(old, blocks, _BLOCK_PIPELINE_VERSION)
    rows = ExtractionCache(pm).get_blocks(old, _BLOCK_PIPELINE_VERSION)
    block_source_snapshot.store(cache, old, rows, "hash")
    path = old
    for name in ("b.txt", "c.txt"):                             # two moves in a row
        target = str(tmp_path / "home" / name)
        shutil.move(path, target)
        assert pm.relink_source(path, target)
        path = target
    fresh = ExtractionCache(pm)
    rows = fresh.get_blocks(path, _BLOCK_PIPELINE_VERSION)
    assert rows[0]["doc_id"] == path and rows[0]["block_id"] == f"{old}_p0_b0"
    assert block_source_snapshot.read(fresh, path, rows)["source_hash"] == "hash"
    rows[0]["exact_text"] = "changed"
    with pytest.raises(ValueError):
        block_source_snapshot.read(fresh, path, rows)


def test_every_table_that_names_a_file_is_updated(pm, tmp_path):
    """A new table with a path column must be added to ``source_paths`` (or excluded here on purpose)."""
    names = {"path", "doc_path", "pdf_path", "source_path"}
    tables = [r[0] for r in pm._conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    found = {(t, r[1]) for t in tables for r in pm._conn.execute(f"PRAGMA table_info({t})").fetchall() if r[1] in names}
    assert found <= set(source_paths._COLUMNS)


def test_dialog_ticks_only_identical_files(pm, service, tmp_path, qapp):
    from types import SimpleNamespace
    from gui.components.dialogs.missing_files_dialog import MissingFilesDialog
    old = _add(pm, tmp_path / "gone" / "a.txt")
    os.remove(old)
    dialog = MissingFilesDialog(SimpleNamespace(source_relink_service=service, bus=None))
    dialog.runner.cancel()
    dialog._fill(service.missing())
    dialog._show_proposals([relink.Proposal(old, "/x/a.txt", relink.DIFFERENT)], chosen=False)
    assert not dialog._ticked()
    dialog._show_proposals([relink.Proposal(old, "/x/a.txt", relink.SAME)], chosen=False)
    assert len(dialog._ticked()) == 1
    dialog.runner.shutdown()
    for worker in dialog.runner._workers:
        worker.wait()
    dialog.deleteLater()
