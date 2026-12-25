"""Large documents: cheap writes, tables only where they can be, no Qt-thread fingerprints."""
from types import SimpleNamespace

import fitz

from core.models.extraction_models import DocumentBlock
from core.project_manager import ProjectManager
from core.services.data.data_dock_service import DataDockService
from core.services.extraction.table_extraction_service import page_has_ruling, table_hint_pages
from tests.services.intelligence.test_producers_and_scheduler import _complete, _setup


def _block(page, text, block_type="paragraph"):
    return DocumentBlock(block_id=f"d_p{page}_b0", doc_id="d", page_num=page,
                         block_type=block_type, exact_text=text, normalized_text=text)


def test_project_database_uses_wal_journaling(tmp_path):
    pm = ProjectManager()
    pm.create_project(str(tmp_path / "big.pdfproj"))
    assert pm._conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert pm._conn.execute("PRAGMA synchronous").fetchone()[0] == 1   # NORMAL


def test_table_hints_come_from_captions_tables_and_numeric_blocks():
    blocks = [
        _block(0, "The cah was the basic unit of Maya society in the colonial period."),
        _block(1, "Table 3.2 Cabildo officers in Ixil, 1765–1768"),
        _block(2, "Figure 4 A map of the region"),
        _block(3, "12 45 7.5 1768 33 21 9 14 88 3.1 —"),
        _block(4, "cells", block_type="table"),
    ]
    assert table_hint_pages(blocks) == {1, 3, 4}


def test_table_detection_skips_pages_without_any_table_sign():
    doc = fitz.open()
    prose = doc.new_page()
    prose.insert_textbox(fitz.Rect(50, 50, 550, 700), "Plain prose. " * 200)
    ruled = doc.new_page()
    for y in range(100, 300, 40):
        ruled.draw_line((50, y), (500, y))
    assert not page_has_ruling(doc.load_page(0)) and page_has_ruling(doc.load_page(1))
    visited = []
    service = DataDockService()
    service._extract_page_tables = lambda page, index, path: visited.append(index) or []
    service.extract_document(doc, "", "d", page_filter=lambda index, page: page_has_ruling(page))
    assert visited == [1]


def test_stage_fingerprint_is_computed_on_the_worker_and_reused(tmp_path):
    _pm, scheduler, _ = _setup()
    _complete(scheduler, "source_registered")
    result = scheduler.run_stage_now("s1", "source_registered")
    assert result["fingerprint"]["producer_version"]
    calls = []
    scheduler._stage_fingerprint = lambda *args, **kwargs: calls.append(args) or {}
    scheduler._finalize(SimpleNamespace(source_id="s1", stage="source_registered",
                                        run_id="run:x", job=None), result)
    assert calls == []


def test_new_project_gets_its_own_vector_index(tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    from core.services.project.project_app_service import ProjectAppService
    pm, llm = MagicMock(), MagicMock()
    pm.project_filepath = ""
    service = ProjectAppService(pm, llm)
    monkeypatch.setattr(service, "settings", MagicMock())
    pm.create_project.side_effect = lambda path: setattr(pm, "project_filepath", path)
    service._create_project(str(tmp_path / "fresh"))
    llm.set_project_database.assert_called_once_with(str(tmp_path / "fresh.pdfproj"))


def test_saving_never_closes_the_connection_under_a_running_stage(tmp_path):
    pm = ProjectManager()
    pm.create_project(str(tmp_path / "long.pdfproj"))
    pm._conn.execute("CREATE TABLE t (n INTEGER)")
    pm._conn.executemany("INSERT INTO t VALUES (?)", [(n,) for n in range(500)])
    connection = pm._conn
    cursor = pm._conn.execute("SELECT n FROM t ORDER BY n")
    first = cursor.fetchmany(10)
    pm.save_project()                       # autosave mid-iteration
    assert pm._conn is connection
    rest = cursor.fetchall()                # used to raise "closed database"
    assert len(first) + len(rest) == 500
