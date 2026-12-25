"""Methodology Library: importing, indexing, profiles and versions, with real files."""
import json
import os
import shutil

import pytest

from core.services.methodology.document_reader import DocumentProblem
from core.services.methodology.files import Cancelled
from core.services.methodology.profiles import DEFAULT_PROFILE_ID
from tests import methodology_helpers as h


@pytest.fixture
def service(tmp_path):
    return h.make_service(tmp_path)


def add(service, path, **details):
    return service.library.import_document(path, details)["source_id"]


def test_epub_import_keeps_exact_text_sections_and_metadata(service, tmp_path):
    source = service.library.source(add(service, h.interview_guide(tmp_path)))
    assert (source["title"], source["status"], source["metadata"]["authors"]) == ("Interview Guide", "ready", ["A. Writer"])
    hit = service.search("saturation")[0]
    assert hit["section"][0] == "Choosing participants"
    blocks = {r["block_id"]: r["text"] for r in service.library.db.block_texts(source["current_version"])}
    pieces = [blocks[s["block_id"]][s["char_start"]:s["char_end"]] for s in hit["spans"]]
    assert "".join(hit["text"].split()) == "".join("".join(pieces).split())       # exact, whatever joins the pieces


def test_library_copy_survives_the_original_and_a_restart(service, tmp_path):
    path = h.interview_guide(tmp_path)
    source_id = add(service, path)
    os.remove(path)
    again = h.make_service(tmp_path)
    assert again.library.source(source_id)["status"] == "ready"
    assert again.search("pilot the interview guide")


def test_pdf_pages_and_printed_labels(service, tmp_path):
    import fitz
    path = h.write_pdf(tmp_path / "guide.pdf", [h.INTERVIEWS * 8, h.SAMPLING * 8])
    with fitz.open(path) as document:
        document.set_page_labels([{"startpage": 0, "prefix": "", "style": "D", "firstpagenum": 41}])
        document.saveIncr()
    add(service, path)
    hit = service.search("purposive saturation")[0]
    assert (hit["location"]["page"], hit["location"]["printed_page"]) == (1, "42")


def test_identical_file_is_not_imported_twice(service, tmp_path):
    first = service.library.import_document(h.interview_guide(tmp_path))
    copy = shutil.copy(tmp_path / "interviews.epub", tmp_path / "other name.epub")
    second = service.library.import_document(str(copy))
    assert second["duplicate"] and second["source_id"] == first["source_id"]
    assert len(service.library.sources()) == 1 and len(os.listdir(service.library.files.folder)) == 1


@pytest.mark.parametrize("name, make, status, words", [
    ("broken.pdf", lambda p: p.write_bytes(b"%PDF-1.4 nonsense"), "corrupt", "damaged"),
    ("broken.epub", lambda p: p.write_bytes(b"not a zip"), "corrupt", "EPUB"),
    ("sheet.xlsx", lambda p: p.write_bytes(b"x"), "unsupported", "cannot be added"),
    ("locked.pdf", lambda p: h.write_pdf(p, [h.INTERVIEWS], encryption=5, user_pw="u", owner_pw="o"), "protected", "password"),
])
def test_unusable_files_are_refused_and_leave_nothing(service, tmp_path, name, make, status, words):
    path = tmp_path / name
    make(path)
    with pytest.raises(DocumentProblem) as problem:
        service.library.import_document(str(path))
    assert problem.value.status == status and words in str(problem.value)
    assert service.library.sources(include_removed=True) == [] and os.listdir(service.library.files.folder) == []


def test_drm_protected_epub_is_refused(service, tmp_path):
    encryption = ('<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" xmlns:enc="http://www.w3.org/2001/04/xmlenc#">'
                  '<enc:EncryptedData><enc:EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"/>'
                  '<enc:CipherData><enc:CipherReference URI="OEBPS/c0.xhtml"/></enc:CipherData></enc:EncryptedData></encryption>')
    path = h.write_epub(tmp_path / "drm.epub", "Locked", [("One", [h.INTERVIEWS])], extra={"META-INF/encryption.xml": encryption})
    with pytest.raises(DocumentProblem) as problem:
        service.library.import_document(path)
    assert problem.value.status == "protected"


def test_scanned_pdf_is_kept_and_asks_for_ocr(service, tmp_path):
    result = service.library.import_document(h.write_pdf(tmp_path / "scan.pdf", ["", "", ""]))
    source = service.library.source(result["source_id"])
    assert source["status"] == "needs_ocr" and "OCR" in source["error"]
    profile = service.profiles.create("Scans", source_ids=[result["source_id"]])
    assert not profile["usable"]


def test_cancelled_import_leaves_nothing(service, tmp_path):
    with pytest.raises(Cancelled):
        service.library.import_document(h.interview_guide(tmp_path), cancelled=lambda: True)
    assert service.library.sources(include_removed=True) == [] and os.listdir(service.library.files.folder) == []


def test_missing_library_copy_is_reported_and_can_be_attached_again(service, tmp_path):
    path = h.interview_guide(tmp_path)
    source_id = add(service, path)
    os.remove(service.library.source(source_id)["path"])
    assert service.library.source(source_id)["status"] == "missing"
    assert service.library.import_document(path)["source_id"] == source_id
    assert service.library.source(source_id)["status"] == "ready"


def test_removing_from_one_profile_changes_no_other(service, tmp_path):
    source_id = add(service, h.interview_guide(tmp_path))
    one, two = (service.profiles.create(n, source_ids=[source_id])["id"] for n in ("One", "Two"))
    service.profiles.set_source(two, source_id, enabled=True, priority=2)
    service.profiles.remove_source(one, source_id)
    assert service.profiles.get(one)["sources"] == []
    assert service.profiles.get(two)["sources"][0]["priority"] == 2
    assert service.library.source(source_id)["status"] == "ready"


def test_profile_life_cycle(service, tmp_path):
    source_id = add(service, h.interview_guide(tmp_path))
    mine = service.profiles.create("History", discipline="History", guidance="Prefer archives.", source_ids=[source_id])
    copy = service.profiles.duplicate(mine["id"])
    assert copy["name"] == "History (copy)" and copy["sources"][0]["source_id"] == source_id
    assert service.profiles.update(copy["id"], name="history")["name"] == "history (2)"
    service.profiles.set_default(copy["id"])
    assert h.make_service(tmp_path).profiles.default_id() == copy["id"]           # persists
    service.profiles.delete(copy["id"])
    assert service.profiles.default_id() == DEFAULT_PROFILE_ID
    for refused in (lambda: service.profiles.delete(DEFAULT_PROFILE_ID),
                    lambda: service.profiles.update(DEFAULT_PROFILE_ID, name="Other"),
                    lambda: service.profiles.create("  ")):
        with pytest.raises(ValueError):
            refused()


def test_profile_choice_order_conversation_project_default(tmp_path):
    projects = h.Projects()
    service = h.make_service(tmp_path, projects=projects)
    a, b = service.profiles.create("A")["id"], service.profiles.create("B")["id"]
    assert service.active_profile()["id"] == DEFAULT_PROFILE_ID
    assert service.set_project_choice("profile_id", a) and service.active_profile()["id"] == a
    assert service.active_profile(b)["id"] == b
    service.profiles.delete(a)
    fallback = service.active_profile()
    assert (fallback["id"], fallback["fell_back"]) == (DEFAULT_PROFILE_ID, a)
    with pytest.raises(ValueError):
        service.set_project_choice("grounding", "maybe")
    projects.project_filepath = None
    assert service.set_project_choice("profile_id", b) is False


def test_replacing_keeps_the_old_edition_for_old_citations(service, tmp_path):
    from core.services.methodology import citations
    from core.services.methodology.reading_targets import GONE, OLDER
    source_id = add(service, h.interview_guide(tmp_path))
    card = citations.methodology_card("M1", service.search("leading questions")[0])
    target = service.citation_target(card)
    assert target.precision.value == "exact" and target.spans[0].quote in card["text"] and target.reason == ""
    newer = h.write_epub(tmp_path / "v2.epub", "Interview Guide", [("New edition", [h.ARCHIVES * 2])])
    service.library.replace_document(source_id, newer)
    assert not service.search("leading questions") and service.search("provenance")
    old = h.make_service(tmp_path).citation_target(json.loads(json.dumps(card)))    # as stored with the chat
    assert old.reason == OLDER and old.navigable and old.source_path == target.source_path
    service.library.remove_document(source_id)
    gone = service.citation_target(card)
    assert not gone.navigable and gone.reason == GONE


def test_reindexing_restores_the_same_passage_ids(service, tmp_path):
    source_id = add(service, h.interview_guide(tmp_path))
    before = service.search("saturation")[0]
    service.library.reindex(source_id)
    after = service.search("saturation")[0]
    assert (before["id"], before["text"], before["spans"]) == (after["id"], after["text"], after["spans"])


def test_vectors_are_kept_and_follow_the_model(tmp_path):
    llm = h.Embedder()
    service = h.make_service(tmp_path, llm=llm)
    add(service, h.interview_guide(tmp_path))
    built = service.vectors.build()
    assert built and service.vectors.missing() == 0
    assert service.vectors.build() == 0 and llm.calls == built                    # nothing embedded twice
    assert h.make_service(tmp_path, llm=h.Embedder("test-embed:latest")).vectors.missing() == 0
    assert h.make_service(tmp_path, llm=h.Embedder("other")).vectors.missing() == built
    assert h.make_service(tmp_path).vectors.missing() == 0                        # no model: nothing to prepare


def test_stopping_embedding_keeps_finished_batches(tmp_path, monkeypatch):
    from core.services.methodology import vectors
    monkeypatch.setattr(vectors, "BATCH", 1)
    service = h.make_service(tmp_path, llm=h.Embedder())
    add(service, h.interview_guide(tmp_path))
    total, steps = service.vectors.missing(), []
    with pytest.raises(Cancelled):
        service.vectors.build(cancelled=lambda: len(steps) >= 1, progress=lambda *a: steps.append(a))
    assert service.vectors.missing() == total - 1


# ------------------------------------------------------------ the included books
def test_included_books_have_verified_files_licences_and_reasons():
    import hashlib
    with open(os.path.join(h.ASSETS, "manifest.json"), encoding="utf-8") as handle:
        manifest = json.load(handle)
    assert len(manifest["documents"]) == 3
    with open(os.path.join(h.ASSETS, "NOTICE.txt"), encoding="utf-8") as handle:
        notice = handle.read()
    for book in manifest["documents"]:
        with open(os.path.join(h.ASSETS, book["file"]), "rb") as handle:
            assert hashlib.sha256(handle.read()).hexdigest() == book["sha256"]
        assert book["licence"].startswith("CC BY") and book["licence_url"] and book["attribution"] and book["modifications"]
        assert book["title"] in notice and book["licence_url"] in notice
    assert [b["reason"] for b in manifest["not_included"]] and all(b["source_url"] for b in manifest["not_included"])


def test_included_books_are_installed_once_and_stay_removed(tmp_path):
    service = h.make_service(tmp_path, assets=h.ASSETS)
    assert len(service.bundled.provision()["added"]) == 3
    default = service.profiles.get(DEFAULT_PROFILE_ID)
    assert default["usable"] and len(default["sources"]) == 3
    assert service.bundled.provision() == {"added": [], "problems": []}
    removed = default["sources"][0]["source_id"]
    service.library.remove_document(removed)
    assert service.bundled.provision()["added"] == []                             # a removed book is not forced back
    with pytest.raises(ValueError):
        service.library.update_metadata(default["sources"][1]["source_id"], {"licence": "mine"})
    assert len(service.bundled.provision(restore=True)["added"]) == 1


def test_missing_or_damaged_included_files_are_reported(tmp_path):
    folder = tmp_path / "assets"
    shutil.copytree(h.ASSETS, folder)
    books = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["documents"]
    os.remove(folder / books[0]["file"])
    (folder / books[1]["file"]).write_bytes(b"damaged")
    result = h.make_service(tmp_path, assets=folder).bundled.provision()
    assert len(result["added"]) == 1 and len(result["problems"]) == 2
    empty = h.make_service(tmp_path / "other").bundled.provision()
    assert empty["added"] == [] and "missing from this installation" in empty["problems"][0]


def test_reader_page_comes_from_the_library_and_only_for_its_files(service, tmp_path):
    path = h.interview_guide(tmp_path)
    source = service.library.source(add(service, path))
    assert service.owns(source["path"]) and not service.owns(path)
    snapshot = service.selection_source_snapshot(source["path"])
    assert snapshot["source_id"] == source["id"] and any("saturation" in b.exact_text for b in snapshot["blocks"])


def test_pdf_citation_has_rectangles_on_its_page(service, tmp_path):
    from core.services.methodology import citations
    add(service, h.write_pdf(tmp_path / "guide.pdf", [h.INTERVIEWS * 8, h.SAMPLING * 8]))
    target = service.citation_target(citations.methodology_card("M1", service.search("purposive saturation")[0]))
    assert target.spans[0].page_index == 1 and target.spans[0].rects


# ------------------------------------------------------------ shipped meaning search
class Nomic(h.Embedder):
    def __init__(self):
        super().__init__("nomic-embed-text")


def test_included_meaning_index_covers_every_passage(tmp_path):
    """Fails when the books, the chunker or the embedding profile changed: run build_meaning_index."""
    llm = Nomic()
    service = h.make_service(tmp_path, llm=llm, assets=h.ASSETS)
    service.bundled.provision()
    assert service.vectors.missing() > 1000 and service.bundled.index.pending()
    assert service.bundled.install_index() == []
    assert service.vectors.missing() == 0 and not service.bundled.index.pending() and llm.calls == 0
    rowids, matrix = service.vectors._matrix(tuple(service.vectors._versions()), service.vectors.identity())
    assert matrix.shape == (len(rowids), 768) and abs((matrix ** 2).sum(axis=1) - 1).max() < 1e-4


def test_prepared_index_respects_another_model_and_fills_gaps(tmp_path):
    other = h.make_service(tmp_path, llm=h.Embedder("other"), assets=h.ASSETS)
    other.bundled.provision()
    source = other.library.sources()[0]
    other.vectors.build([source["id"]])
    other.bundled.install_index()
    assert source["current_version"] not in other.bundled.index.pending()
    assert other.vectors.missing([source["id"]]) == 0                             # the user's vectors were kept
    llm = Nomic()
    service = h.make_service(tmp_path, llm=llm, assets=h.ASSETS)
    assert service.vectors.missing() > 0
    assert service.vectors.build() == 0 and service.vectors.missing() == 0 and llm.calls == 0


def test_damaged_meaning_index_is_reported_and_never_used(tmp_path):
    folder = tmp_path / "assets"
    shutil.copytree(h.ASSETS, folder)
    (folder / "meaning_index.npz").write_bytes(b"damaged")
    service = h.make_service(tmp_path, llm=Nomic(), assets=folder)
    service.bundled.provision()
    assert "missing or damaged" in service.bundled.install_index()[0] and service.vectors.missing() > 1000
