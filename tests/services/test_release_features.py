"""What this version hides or marks as a beta, and what an imported pack may not bring."""

import json
import zipfile

import pytest

from core.registries import release_availability as release

BETA = {release.BOARD_AI, release.METHODS_GUIDANCE, release.CHART_DATA}


@pytest.fixture(autouse=True)
def as_released(monkeypatch):
    monkeypatch.delenv(release.ENV, raising=False)


def test_the_release_settings():
    from core.registries import local_features
    local = local_features.call("features", default={})
    assert set(release.RELEASE) - set(local) == BETA and all(release.is_beta(name) for name in BETA)
    assert not any(release.is_available(name) for name in local)        # on a developer's computer
    assert release.label(release.BOARD_AI, "AI") == "AI (Beta)" and release.label("anything", "Notes") == "Notes"


def test_the_app_is_the_same_without_the_unfinished_features(monkeypatch):
    from core.registries import local_features
    monkeypatch.setattr(local_features, "find_spec", lambda _name: None)
    assert local_features.call("features", default={}) == {}
    assert local_features.call("research_nav", package=local_features.GUI, default=[]) == []


def test_a_pack_shows_and_imports_only_what_this_version_has(tmp_path):
    from core.services.packs.pack_service import PackService
    pack, removed = tmp_path / "old.ppack", {"blueprints": ["Mine"], "steps": ["ask"], "analysis_templates": ["map"]}
    with zipfile.ZipFile(pack, "w") as archive:
        archive.writestr("manifest.json", json.dumps({
            "pack_id": "p", "name": "P", "ppack_version": "1.0", "app_version": "", "created_at": "", "description": "",
            "categories": removed, "dependencies": {}}))
        archive.writestr("blueprints/mine.json", json.dumps({"_pack_id": "Mine", "name": "Mine", "steps": []}))
    service = PackService()
    assert not set(removed) & set(service.get_exportable_categories())
    manifest, shown = service.preview_pack(str(pack))
    assert not any(shown.values()) and service.unavailable_categories(manifest) == list(removed)
    assert service.import_pack(str(pack), {name: [] for name in removed}) == {}


def test_only_zotero_is_built_into_the_program():
    from core.plugins.plugin_folders import BUNDLED
    assert BUNDLED == ("zotero",)
    spec = open("main.spec", encoding="utf-8").read()
    assert "in BUNDLED" in spec and "os.walk('plugins')" not in spec
