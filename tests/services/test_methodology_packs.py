"""Methodology profiles in .ppack files: sharing, attaching, conflicts and hostile packs."""
import json
import os
import zipfile

import pytest

from core.services.methodology.pack import DATA_FILE, LICENCE_FILE, PACK_CATEGORY
from core.services.methodology.profiles import DEFAULT_PROFILE_ID
from tests import methodology_helpers as h


@pytest.fixture
def home(tmp_path):
    (tmp_path / "a").mkdir()
    service = h.make_service(tmp_path / "a")
    source = service.library.import_document(h.interview_guide(tmp_path), {"licence": "All rights reserved"})["source_id"]
    service.source_id = source
    service.profile = service.profiles.create("Fieldwork", discipline="Sociology", guidance="Prefer interviews.\nBe brief.",
                                              source_ids=[source])
    service.profiles.set_source(service.profile["id"], source, enabled=True, priority=2)
    return service


@pytest.fixture
def other(tmp_path):
    (tmp_path / "b").mkdir()
    return h.make_service(tmp_path / "b")


def export(service, path, ids=None, confirm=()):
    packs = h.pack_service(service)
    service.pack.confirm_rights(confirm)
    packs.export_pack(str(path), {PACK_CATEGORY: ids or [service.profile["id"]]}, "Fieldwork")
    assert packs.failures == []
    return str(path)


def bring_in(service, path, renames=None):
    packs = h.pack_service(service)
    _manifest, categories = packs.preview_pack(path)
    ids = [item.item_id for item in categories.get(PACK_CATEGORY, [])]
    summary = packs.import_pack(path, {PACK_CATEGORY: ids}, renames) if ids else {}
    service.library.index_pending()
    return packs, summary


def members(path):
    with zipfile.ZipFile(path) as archive:
        return archive.namelist(), json.loads(archive.read(DATA_FILE)), archive.read(LICENCE_FILE).decode()


def rewrite(path, target, change=None, files=None):
    """Copy a pack, editing its methodology data or its members."""
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w") as out:
        for name in source.namelist():
            data = source.read(name)
            if name == DATA_FILE and change:
                record = json.loads(data)
                change(record)
                data = json.dumps(record).encode()
            out.writestr(name, (files or {}).get(name, data))
    return str(target)


def untouched(service):
    return service.library.sources(include_removed=True) == [] and len(service.profiles.list()) == 1 \
        and os.listdir(service.library.files.folder) == []


def test_own_documents_travel_as_details_until_rights_are_confirmed(home, tmp_path):
    assert home.pack_handler() and home.pack.export_plan([home.profile["id"]])[0]["state"] == "needs_rights"
    names, data, _ = members(export(home, tmp_path / "details.ppack"))
    assert not [n for n in names if "/documents/" in n] and data["documents"][0]["checksum"]
    names, _, licences = members(export(home, tmp_path / "full.ppack", confirm=[home.source_id]))
    assert len([n for n in names if "/documents/" in n]) == 1 and "All rights reserved" in licences
    names, _, _ = members(export(home, tmp_path / "again.ppack"))                 # confirmation is for one export
    assert not [n for n in names if "/documents/" in n]


def test_pack_holds_no_paths_or_index_data(home, tmp_path):
    names, data, _ = members(export(home, tmp_path / "p.ppack", confirm=[home.source_id]))
    text = json.dumps(data)
    assert str(tmp_path) not in text and os.path.expanduser("~") not in text
    assert set(data) == {"schema_version", "index_version", "profiles", "documents"} and "vector" not in text
    assert {n.split("/")[0] for n in names} == {"methodology", "manifest.json"}


def test_round_trip_on_a_new_computer(home, other, tmp_path):
    from core.services.methodology import citations
    card = citations.methodology_card("M1", home.search("saturation")[0])
    packs, summary = bring_in(other, export(home, tmp_path / "p.ppack", confirm=[home.source_id]))
    assert packs.failures == [] and summary == {PACK_CATEGORY: 1}
    profile = other.profiles.get(home.profile["id"])
    assert [profile[k] for k in ("name", "discipline", "guidance")] == ["Fieldwork", "Sociology", "Prefer interviews.\nBe brief."]
    assert profile["sources"][0]["priority"] == 2 and profile["usable"]
    assert other.search("saturation")[0]["text"] == card["text"]
    assert other.citation_target(card).precision.value == "exact"                 # the same citation opens there


def test_details_only_pack_then_attach_the_file(home, other, tmp_path):
    bring_in(other, export(home, tmp_path / "p.ppack"))
    profile = other.profiles.get(home.profile["id"])
    source = other.library.source(profile["sources"][0]["source_id"])
    assert not profile["usable"] and source["status"] == "missing" and source["metadata"]["licence"] == "All rights reserved"
    wrong = other.library.replace_document(source["id"], h.archive_guide(tmp_path))
    assert wrong["different_file"]
    fresh = h.make_service(tmp_path / "c")
    bring_in(fresh, str(tmp_path / "p.ppack"))
    result = fresh.library.replace_document(source["id"], str(tmp_path / "interviews.epub"))
    assert not result["different_file"] and fresh.profiles.get(home.profile["id"])["usable"]


def test_document_already_here_is_reused(home, other, tmp_path):
    mine = other.library.import_document(str(tmp_path / "interviews.epub"))["source_id"]
    bring_in(other, export(home, tmp_path / "p.ppack", confirm=[home.source_id]))
    assert [s["id"] for s in other.library.sources()] == [mine]
    assert other.profiles.get(home.profile["id"])["sources"][0]["source_id"] == mine


def test_conflicts_rename_replace_and_identical(home, tmp_path):
    path = export(home, tmp_path / "p.ppack")
    packs = h.pack_service(home)
    items = packs.preview_pack(path)[1]
    chosen = {PACK_CATEGORY: [home.profile["id"]]}
    assert packs.find_import_conflicts(items, chosen) == []                       # unchanged: nothing to decide
    home.profiles.update(home.profile["id"], guidance="Edited here.")
    assert [c.item_id for c in packs.find_import_conflicts(items, chosen)] == [home.profile["id"]]
    bring_in(home, path, {home.profile["id"]: "Fieldwork from Sam"})
    assert home.profiles.get(home.profile["id"])["guidance"] == "Edited here."
    assert any(p["name"] == "Fieldwork from Sam" for p in home.profiles.list())
    bring_in(home, path)
    assert home.profiles.get(home.profile["id"])["guidance"].startswith("Prefer interviews.")


def test_included_profile_is_never_overwritten(home, other, tmp_path):
    home.profiles.update(DEFAULT_PROFILE_ID, guidance="Theirs")
    bring_in(other, export(home, tmp_path / "p.ppack", ids=[DEFAULT_PROFILE_ID]))
    assert other.profiles.get(DEFAULT_PROFILE_ID)["guidance"] == ""
    assert [p["guidance"] for p in other.profiles.list() if not p["protected"]] == ["Theirs"]


def test_included_books_travel_with_their_licences(other, tmp_path):
    shipped = h.make_service(tmp_path / "s", assets=h.ASSETS)
    shipped.bundled.provision()
    shipped.profile = shipped.profiles.get(DEFAULT_PROFILE_ID)
    names, _data, licences = members(export(shipped, tmp_path / "p.ppack"))
    assert len([n for n in names if "/documents/" in n]) == 3 and "CC BY-SA 4.0" in licences and "Hurst" in licences
    packs, _ = bring_in(other, str(tmp_path / "p.ppack"))
    assert packs.failures == [] and all(s["status"] == "ready" for s in other.library.sources())


def test_a_pack_cannot_declare_a_file_free_to_share(home, other, tmp_path):
    def claim(data):
        data["documents"][0]["metadata"]["redistributable"] = True
    path = rewrite(export(home, tmp_path / "p.ppack", confirm=[home.source_id]), tmp_path / "claim.ppack", claim)
    bring_in(other, path)
    other.pack_handler()
    assert other.pack.export_plan([home.profile["id"]])[0]["state"] == "needs_rights"


def test_packs_without_methodology_still_work(other, tmp_path):
    path = tmp_path / "old.ppack"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps({
            "pack_id": "1", "name": "Old", "description": "", "app_version": "1", "created_at": "", "ppack_version": 1,
            "categories": {"themes": []}, "dependencies": {}}))
    packs = h.pack_service(other)
    manifest, categories = packs.preview_pack(str(path))
    assert manifest.name == "Old" and PACK_CATEGORY not in categories and packs.failures == []


def _set(key, value):
    return lambda data: data["documents"][0].update({key: value})


@pytest.mark.parametrize("change", [
    _set("file", "../../evil.epub"), _set("file", "methodology/documents/absent.epub"), _set("checksum", "zz"),
    _set("checksum", "0" * 64), lambda d: d.update(schema_version=99), lambda d: d.pop("profiles"),
    lambda d: d["profiles"][0]["sources"][0].update(document="ms:unknown"), lambda d: d["profiles"][0].update(id="../x"),
    lambda d: d["documents"].append(d["documents"][0]), lambda d: d["profiles"][0].update(name=""),
])
def test_damaged_or_hostile_packs_change_nothing(home, other, tmp_path, change):
    path = rewrite(export(home, tmp_path / "p.ppack", confirm=[home.source_id]), tmp_path / "bad.ppack", change)
    packs = h.pack_service(other)
    packs.preview_pack(path)
    packs.import_pack(path, {PACK_CATEGORY: []})
    assert packs.failures and untouched(other)


def test_path_traversal_member_is_refused(other, tmp_path):
    path = tmp_path / "evil.ppack"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"pack_id": "1", "name": "x", "categories": {PACK_CATEGORY: []}}))
        archive.writestr("../../outside.txt", "x")
    packs = h.pack_service(other)
    assert packs.preview_pack(str(path)) == (None, {}) and packs.failures and untouched(other)


def test_failure_half_way_rolls_everything_back(home, other, tmp_path, monkeypatch):
    path = export(home, tmp_path / "p.ppack", confirm=[home.source_id])

    def fail(*_args, **_kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(type(other.profiles), "add_source", fail)
    packs, summary = bring_in(other, path)
    assert summary == {} and "disk full" in packs.failures[0] and untouched(other)
