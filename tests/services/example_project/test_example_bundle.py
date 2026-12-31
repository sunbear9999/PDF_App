"""Building, checking and copying the example project. All of it with a project made here."""
import json
import shutil
import sqlite3
import zipfile

import pytest

import example_project_helpers as example
from core.services.example_project import builder, files, objects, release_checks, validator, working_copy
from core.services.example_project.__main__ import main
from core.services.example_project.bundle import ExampleError, read_bundle


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return example.make_bundle(tmp_path_factory.mktemp("example"))


@pytest.fixture
def bundle_dir(built, tmp_path):
    return shutil.copytree(built, tmp_path / "bundle")


def test_a_finished_example_passes_and_reports_what_it_holds(bundle_dir, capsys):
    report = validator.validate(bundle_dir)
    assert report.problems == []
    assert any("1 vectors of 8 numbers" in fact for fact in report.facts)
    assert main(["--folder", str(bundle_dir), "validate"]) == 0
    assert "Ready for release" in capsys.readouterr().out


def test_the_manifest_says_how_the_index_was_made(bundle_dir):
    recorded = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))["embedding"]
    assert recorded["model"] == example.MODEL and recorded["lowercase"] is True
    assert recorded["query_prefix"] == "search_query: " and recorded["split_version"]
    assert recorded["distances"] == {"pdf_workspace": "l2"} and recorded["made_by"].startswith("chromadb ")
    example.edit_json(bundle_dir / "manifest.json", embedding={**recorded, "query_prefix": "query: ", "digest": ""})
    report = validator.validate(bundle_dir)
    assert any("other rules" in problem for problem in report.problems)
    assert any("exact copy" in warning for warning in report.warnings)


def test_packing_leaves_the_authors_project_alone_and_private_things_out(tmp_path):
    project = example.make_project(tmp_path / "author")
    before = project.read_bytes()
    folder = tmp_path / "bundle"
    builder.init(folder)
    example.edit_json(folder / "manifest.json", title="T", summary="S")
    builder.build(project, folder)
    assert project.read_bytes() == before
    with zipfile.ZipFile(folder / "project.zip") as archive:
        packed = archive.read(project.name)
    assert b"private words" not in packed
    assert str(tmp_path).encode() not in packed


def test_copy_has_linked_documents_the_same_ids_and_a_mark(bundle_dir, tmp_path):
    bundle = read_bundle(bundle_dir)
    project = working_copy.make_copy(bundle, tmp_path / "Bücher und Daten")
    with files.closed_project(project) as conn:
        for (path,) in conn.execute("SELECT path FROM sources"):
            assert path.startswith(str(project.parent)) and open(path, "rb").read(4) == b"%PDF"
        for entry in example.OBJECTS.values():
            assert objects.find(conn, entry["kind"], entry["id"]) is not None
        assert conn.execute("SELECT doc_id FROM highlights").fetchone()[0].startswith(str(project.parent))
    assert files.mark_of(project)["id"] == bundle.id


def test_copies_never_share_a_folder_and_never_touch_the_bundle(bundle_dir, tmp_path):
    bundle, before = read_bundle(bundle_dir), (bundle_dir / "project.zip").read_bytes()
    first, second = (working_copy.make_copy(bundle, tmp_path / "user") for _ in range(2))
    assert first.parent.name == "Tiny example" and second.parent.name == "Tiny example (2)"
    with files.closed_project(second, write=True) as conn:
        conn.execute("DELETE FROM sources")
    assert (bundle_dir / "project.zip").read_bytes() == before
    with files.closed_project(first) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 2


def test_damaged_archive_is_refused_and_leaves_nothing(bundle_dir, tmp_path):
    archive = bundle_dir / "project.zip"
    archive.write_bytes(archive.read_bytes()[:-200])
    with pytest.raises(ExampleError, match="damaged"):
        working_copy.make_copy(read_bundle(bundle_dir), tmp_path / "user")
    assert not list((tmp_path / "user").glob("*")) if (tmp_path / "user").exists() else True
    assert validator.validate(bundle_dir).problems


def test_archive_without_a_document_is_refused_and_cleaned_up(bundle_dir, tmp_path):
    archive = bundle_dir / "project.zip"
    with zipfile.ZipFile(archive) as old, zipfile.ZipFile(bundle_dir / "new.zip", "w", zipfile.ZIP_DEFLATED) as new:
        for item in old.namelist():
            if not item.endswith("First paper.pdf"):
                new.writestr(item, old.read(item))
    (bundle_dir / "new.zip").replace(archive)
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    from core.utils.file_hash import file_sha256
    example.edit_json(bundle_dir / "manifest.json", archive={**manifest["archive"], "sha256": file_sha256(str(archive))})
    with pytest.raises(ExampleError, match="document"):
        working_copy.make_copy(read_bundle(bundle_dir), tmp_path / "user")
    assert list((tmp_path / "user").iterdir()) == []


def test_set_aside_keeps_everything_under_a_new_name(bundle_dir, tmp_path):
    project = working_copy.make_copy(read_bundle(bundle_dir), tmp_path / "user")
    content = project.read_bytes()
    kept = working_copy.set_aside(project)
    assert not project.exists() and (kept / project.name).read_bytes() == content


@pytest.mark.parametrize("spoil, expected", [
    (lambda f: (f / "NOTICE.txt").write_text("CHANGE ME"), "NOTICE.txt"),
    (lambda f: example.edit_json(f / "SOURCES.json", documents=[]), "redistributed"),
    (lambda f: example.edit_json(f / "objects.json", ghost={"kind": "card", "id": "nobody"}), "ghost"),
    (lambda f: example.edit_json(f / "objects.json", odd={"kind": "castle", "id": "x"}), "odd"),
    (lambda f: example.edit_json(f / "manifest.json", embedding={"model": "m", "dimensions": 3, "vectors": 1}), "index"),
])
def test_what_must_not_be_released_is_named(bundle_dir, spoil, expected):
    spoil(bundle_dir)
    assert any(expected in problem for problem in validator.validate(bundle_dir).problems)


@pytest.mark.parametrize("text, personal", [
    ("/home/ada/papers/x.pdf", True), ("C:\\Users\\Ada\\x.pdf", True), ('{"p": "C:\\\\Users\\\\Ada\\\\x"}', True),
    ("doc:/home/ada/x.pdf_p1_b2", True), ("https://example.gov/home/page/2", False),
    ("/var/tmp/papyrus-example/x.pdf", False), ("the home/office split", False),
])
def test_personal_folders_are_found_also_inside_ids(text, personal):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (a TEXT, b BLOB)")
    conn.execute("INSERT INTO t VALUES (?, ?)", (text, text.encode()))
    assert len(list(release_checks.personal_paths(conn))) == (2 if personal else 0)


def test_a_folder_without_an_example_or_an_unbuilt_one_says_so(tmp_path):
    with pytest.raises(ExampleError, match="not included"):
        read_bundle(tmp_path)
    builder.init(tmp_path)
    with pytest.raises(ExampleError, match="not been built"):
        read_bundle(tmp_path)


def test_two_embedding_models_cannot_be_mixed(tmp_path):
    project = example.make_project(tmp_path / "author")
    with files.closed_project(project, write=True) as conn:
        conn.execute("INSERT INTO intelligence_artifact_embeddings (artifact_id, status, model_name) VALUES ('x', 'complete', 'other')")
    builder.init(tmp_path / "bundle")
    example.edit_json(tmp_path / "bundle" / "manifest.json", title="T", summary="S")
    with pytest.raises(ExampleError, match="several embedding models"):
        builder.build(project, tmp_path / "bundle")


def test_removed_document_does_not_stop_the_build_but_is_mentioned(tmp_path):
    folder = example.make_bundle(tmp_path)
    project = tmp_path / "author" / "Tiny example.pdfproj"
    with files.closed_project(project, write=True) as conn:
        conn.execute("UPDATE sources SET state_json = '{\"is_removed\": true}' WHERE title = 'First paper.pdf'")
    (tmp_path / "author" / "documents" / "First paper.pdf").unlink()
    assert len(builder.build(project, folder)["documents"]) == 1
    report = validator.validate(folder)
    assert not report.problems and any("First paper.pdf was removed" in text for text in report.warnings)


def test_results_of_an_older_version_are_a_warning(tmp_path):
    folder, project = example.make_bundle(tmp_path), tmp_path / "author" / "Tiny example.pdfproj"
    with files.closed_project(project, write=True) as conn:
        conn.execute("INSERT INTO intelligence_stage_runs (run_id, source_id, stage, status, producer_version) "
                     "VALUES ('r', 's', 'entities', 'complete', '0.1')")
    assert builder.build(project, folder)["stages"] == {"entities": ["0.1"]}
    report = validator.validate(folder)
    assert not report.problems and any("'entities' were made by version 0.1" in text for text in report.warnings)


def test_shipped_example_is_hidden_or_ready():
    """The release check: users see the example as soon as it is built, so then it must pass."""
    from core.services.example_project.bundle import bundle_folder
    try:
        read_bundle()
    except ExampleError:
        return
    assert validator.validate(bundle_folder()).problems == []
