"""Preparing the author's project, and the checks that nothing private or unusable is packed."""
import json
import os
import sqlite3
import sys

import fitz
import pytest

import example_project_helpers as example
from core.db import source_paths
from core.project_manager import ProjectManager
from core.services.example_project import builder, files, prepare, release_checks, validator, vector_index
from core.services.example_project.bundle import ExampleError, is_plain_name

LICENCE = "distributed under the Creative Commons Attribution 4.0 International License"


def _papers(folder):
    """Two PDFs that state who they are, one of them under a name Windows refuses."""
    odd = "A second paper.pdf" if sys.platform == "win32" else "A second paper: with a colon.pdf"
    project = example.make_project(folder, documents=("First paper.pdf", odd))
    for number, name in enumerate(("First paper.pdf", odd), start=1):
        path = folder / "documents" / name
        with fitz.open() as doc:
            doc.new_page().insert_text((72, 72), f"Published online: 3 May 202{number}\n{LICENCE}")
            doc.set_metadata({"title": f"Trees: part {number}", "author": "Ada Example, Bo Other",
                              "subject": f"Journal of Tests, doi:10.1000/x{number}"})
            path.unlink()
            doc.save(str(path))
    return project


def _check(folder, **changes):
    data = json.loads((folder / prepare.DOCUMENTS).read_text(encoding="utf-8"))
    data["checked"] = True
    data["documents"][0].update(changes)
    (folder / prepare.DOCUMENTS).write_text(json.dumps(data), encoding="utf-8")
    return data["documents"]


def test_names_every_system_accepts():
    assert is_plain_name("Schwaab 2021 - Bäume.pdf")
    for name in ("a:b.pdf", "a/b.pdf", "a?.pdf", "nul.pdf", "COM1", "ends with dot.", " a.pdf", "a\n.pdf", ""):
        assert not is_plain_name(name)


def test_documents_say_who_they_are_and_nothing_is_stored_before_it_was_checked(tmp_path):
    project, folder = _papers(tmp_path / "author"), tmp_path / "tidy"
    before = project.read_bytes()
    prepare.propose(project, folder)
    with pytest.raises(ExampleError, match="checked"):
        prepare.prepare(project, folder)
    entries = _check(folder)
    by_doi = {entry["doi"]: entry for entry in entries}
    first = by_doi["10.1000/x1"]
    assert (first["year"], first["journal"], first["new_name"]) == ("2021", "Journal of Tests", "Example 2021 - Trees part 1.pdf")
    assert first["licence_proof"]["page"] == 1 and "4.0" in first["licence_proof"]["text"]
    target, _done = prepare.prepare(project, folder)
    assert project.read_bytes() == before
    manager = ProjectManager()
    assert manager.load_project(str(target))
    try:
        assert sorted(source["title"] for source in manager.list_sources()) == [
            "Example 2021 - Trees part 1.pdf", "Example 2022 - Trees part 2.pdf"]
        details = [manager.get_citation(source["path"]) for source in manager.list_sources()]
        assert {(d["authors"], d["year"], d["doi"]) for d in details} == {
            ("Ada Example, Bo Other", "2021", "10.1000/x1"), ("Ada Example, Bo Other", "2022", "10.1000/x2")}
    finally:
        example.close(manager)
    with pytest.raises(ExampleError, match="exists already"):
        prepare.prepare(project, folder)


@pytest.mark.parametrize("name, message", [("a:b.pdf", "Windows"), ("Example 2022 - Trees part 2.pdf", "same new name")])
def test_bad_new_names_are_refused(tmp_path, name, message):
    project, folder = _papers(tmp_path / "author"), tmp_path / "tidy"
    prepare.propose(project, folder)
    entries = _check(folder)
    other = next(e for e in entries if e["new_name"] != name)
    data = json.loads((folder / prepare.DOCUMENTS).read_text(encoding="utf-8"))
    next(e for e in data["documents"] if e["sha256"] == other["sha256"])["new_name"] = name
    (folder / prepare.DOCUMENTS).write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ExampleError, match=message):
        prepare.prepare(project, folder)


def test_a_document_changed_after_the_check_is_refused(tmp_path):
    project, folder = _papers(tmp_path / "author"), tmp_path / "tidy"
    prepare.propose(project, folder)
    _check(folder, sha256="0" * 64)
    with pytest.raises(ExampleError, match="New or changed"):
        prepare.prepare(project, folder)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows cannot hold such a file")
def test_a_name_windows_refuses_is_not_packed(tmp_path):
    project, folder = _papers(tmp_path / "author"), tmp_path / "bundle"
    builder.init(folder)
    example.edit_json(folder / "manifest.json", title="T", summary="S")
    with pytest.raises(ExampleError, match="prepare"):
        builder.build(project, folder)


def test_a_moved_document_takes_every_saved_mention_along(tmp_path):
    project = example.make_project(tmp_path / "author")
    with files.closed_project(project, write=True) as conn:
        old = conn.execute("SELECT path FROM sources").fetchone()[0]
        nested = json.dumps({"anchor": {"source_path": old, "quote": f"see {old} there", "id": f"{old}_p0_b1"}})
        conn.execute("UPDATE highlights SET rect_coords = ?", (nested,))
        conn.execute("UPDATE entities SET properties = ? WHERE id = 'card-claim'",
                     (json.dumps({"text": "A claim", "sources": {f"path:{old}": 1}}),))
        conn.execute("UPDATE intelligence_artifacts SET metadata_json = ? WHERE artifact_id = 'passage-1'", (nested,))
        files.move_sources(conn, lambda path: "/new/Ünï.pdf" if path == old else None)
        moved = json.loads(conn.execute("SELECT rect_coords FROM highlights").fetchone()[0])["anchor"]
        assert moved == {"source_path": "/new/Ünï.pdf", "quote": f"see {old} there", "id": f"{old}_p0_b1"}
        card = json.loads(conn.execute("SELECT properties FROM entities WHERE id = 'card-claim'").fetchone()[0])
        assert list(card["sources"]) == ["path:/new/Ünï.pdf"]
        assert '"source_path": "' + old not in conn.execute(
            "SELECT metadata_json FROM intelligence_artifacts WHERE artifact_id = 'passage-1'").fetchone()[0]


def test_windows_paths_in_json_move_too(tmp_path):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE sources (path, title, updated_at)")
    conn.execute("CREATE TABLE highlights (doc_id, rect_coords)")
    old = "C:\\Users\\Zoë\\a.pdf"
    for plain in (True, False):
        conn.execute("INSERT INTO highlights VALUES (?, ?)", (old, json.dumps({"source_path": old}, ensure_ascii=plain)))
    source_paths.rewrite(conn, old, "/home/x/a.pdf")
    assert [json.loads(row[0]) for row in conn.execute("SELECT rect_coords FROM highlights")] == [{"source_path": "/home/x/a.pdf"}] * 2


def test_text_kept_twice_is_packed_once(tmp_path):
    project = example.make_project(tmp_path / "author")
    with files.closed_project(project, write=True) as conn:
        source, path = conn.execute("SELECT id, path FROM sources").fetchone()
        other = conn.execute("SELECT path FROM sources WHERE id != ?", (source,)).fetchone()[0]
        # The path's copy may be from an older version: processing again renews only the document's own.
        for doc, block, version in ((source, "b1", "2"), (path, f"{path}_p0_b1", "2"), (path, f"{path}_p0_b1 old", "1"),
                                    (other, "only copy", "1")):
            conn.execute("INSERT INTO extraction_blocks (block_id, doc_id, page_num, exact_text, extractor_name, extractor_version) "
                         "VALUES (?, ?, 0, 'x', 'pdf', ?)", (block, doc, version))
        builder._drop_duplicate_text(conn)
        assert {row[0] for row in conn.execute("SELECT block_id FROM extraction_blocks")} == {"b1", "only copy"}


def test_the_index_forgets_every_earlier_place_of_a_document(tmp_path):
    project = example.make_project(tmp_path / "author")
    index = tmp_path / "author" / f"{project.name}_chroma_db"
    with files.closed_project(project) as conn:
        source = conn.execute("SELECT id FROM sources WHERE path LIKE '%First%'").fetchone()[0]
    vector_index.rewrite(index, {source: "/papyrus-example/new.pdf"})
    with vector_index.opened_copy(index) as client:
        row = client.get_collection("pdf_workspace").get(include=["metadatas", "embeddings", "documents"])
    assert (row["metadatas"][0]["doc_id"], row["metadatas"][0]["doc_name"]) == ("/papyrus-example/new.pdf", "new.pdf")
    assert list(row["embeddings"][0]) == pytest.approx([0.1] * 8) and row["documents"] == ["Text of the first paper"]
    files_in_index = b"".join(path.read_bytes() for path in index.rglob("*") if path.is_file())
    assert os.path.dirname(str(tmp_path)).encode() not in files_in_index


def test_release_is_stopped_by_a_missing_passage_a_changed_file_or_a_wrong_licence_page(tmp_path):
    folder = example.make_bundle(tmp_path)
    data = json.loads((folder / "SOURCES.json").read_text(encoding="utf-8"))
    data["documents"][0].update(sha256="0" * 64, licence_proof={"page": 1, "text": "CC BY 4.0"})
    (folder / "SOURCES.json").write_text(json.dumps(data), encoding="utf-8")
    problems = "\n".join(validator.validate(folder).problems)
    assert "not the file its license was checked for" in problems and "is not on page 1" in problems


def test_release_is_stopped_when_a_passage_is_not_indexed(tmp_path, monkeypatch):
    make = example._index
    monkeypatch.setattr(example, "_index", lambda folder, source, model: (make(folder, source, model), _forget(folder)))
    assert any("not in the search index" in problem for problem in validator.validate(example.make_bundle(tmp_path)).problems)


def _forget(folder):
    client = vector_index._open(folder)
    collection = client.get_collection("pdf_workspace")
    collection.upsert(ids=["other"], documents=["x"], embeddings=[[0.2] * 8])
    collection.delete(ids=["passage-1"])


def test_personal_folders_are_found_wherever_they_hide(tmp_path):
    report = validator.Report()
    project = tmp_path / "p.pdfproj"
    with sqlite3.connect(project) as conn:
        conn.execute("PRAGMA secure_delete = OFF")
        conn.execute("CREATE TABLE t (x)")
        conn.execute("INSERT INTO t VALUES ('/home/ada/papers')")
        conn.commit()
        conn.execute("DELETE FROM t")
    with files.closed_project(project) as conn:
        release_checks.check_personal(project, conn, report)
    assert "unused parts" in report.problems[0]


def test_names_too_long_for_windows_are_reported(tmp_path):
    report = validator.Report()
    project = tmp_path / "p.pdfproj"
    (tmp_path / ("x" * 160 + ".pdf")).touch()
    release_checks.check_lengths(None, project, report)
    assert "too long for Windows" in report.problems[0]
