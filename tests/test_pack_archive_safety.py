from __future__ import annotations

import json
import os
import stat
import warnings
import zipfile
from pathlib import Path

import pytest

from core.services.packs import archive_safety
from core.services.packs.archive_safety import (
    ArchiveLimits,
    UnsafeArchiveError,
    publish_staged_directories,
    validate_archive,
)
from core.services.packs.pack_service import PackService
import core.services.packs.pack_service as pack_service_module


def _manifest(categories: dict[str, list[str]] | None = None) -> bytes:
    return json.dumps(
        {
            "pack_id": "test-pack",
            "name": "Test Pack",
            "description": "",
            "app_version": "test",
            "created_at": "2026-09-28T00:00:00+00:00",
            "ppack_version": "1.0",
            "categories": categories or {},
            "dependencies": {},
        }
    ).encode("utf-8")


def _write_pack(
    path: Path,
    entries: list[tuple[str | zipfile.ZipInfo, bytes]],
    *,
    categories: dict[str, list[str]] | None = None,
) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", _manifest(categories))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            for name, content in entries:
                archive.writestr(name, content)


@pytest.mark.parametrize(
    "malicious_name",
    [
        "plugins/demo/../../escape.py",
        "plugins/demo/../escape.py",
        "plugins\\demo\\..\\escape.py",
        "/plugins/demo/plugin.py",
        "C:/plugins/demo/plugin.py",
        "plugins//demo/plugin.py",
        "plugins/./demo/plugin.py",
    ],
)
def test_import_rejects_unsafe_paths_before_filesystem_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, malicious_name: str
) -> None:
    pack_path = tmp_path / "malicious.ppack"
    plugins_root = tmp_path / "plugins"
    _write_pack(
        pack_path,
        [(malicious_name, b"raise RuntimeError('should never run')")],
        categories={"plugins": ["demo"]},
    )
    monkeypatch.setattr(pack_service_module, "_plugins_dir", lambda: str(plugins_root))
    errors: list[str] = []
    service = PackService()
    service.operation_failed.connect(errors.append)

    result = service.import_pack(str(pack_path), {"plugins": ["demo"]})

    assert result == {}
    assert not plugins_root.exists()
    assert not (tmp_path / "escape.py").exists()
    assert errors and errors[-1].startswith("Import failed:")


def test_preview_rejects_case_conflicting_members(tmp_path: Path) -> None:
    pack_path = tmp_path / "duplicate.ppack"
    _write_pack(
        pack_path,
        [
            ("plugins/demo/plugin.py", b"FIRST = True"),
            ("Plugins/demo/plugin.py", b"SECOND = True"),
        ],
        categories={"plugins": ["demo"]},
    )
    errors: list[str] = []
    service = PackService()
    service.operation_failed.connect(errors.append)

    manifest, categories = service.preview_pack(str(pack_path))

    assert manifest is None
    assert categories == {}
    assert errors and "case-insensitive filesystems" in errors[-1]


def test_preview_rejects_case_conflicting_ancestor_directories(tmp_path: Path) -> None:
    pack_path = tmp_path / "ancestor-alias.ppack"
    _write_pack(
        pack_path,
        [
            ("plugins/Demo/plugin.py", b"FIRST = True"),
            ("plugins/demo/readme.txt", b"different leaf name"),
        ],
        categories={"plugins": ["Demo", "demo"]},
    )

    manifest, categories = PackService().preview_pack(str(pack_path))

    assert manifest is None
    assert categories == {}


@pytest.mark.parametrize(
    "nonportable_name",
    ["plugins/demo./plugin.py", "plugins/demo/aux.py", "plugins/demo/file. "],
)
def test_preview_rejects_nonportable_windows_names(
    tmp_path: Path, nonportable_name: str
) -> None:
    pack_path = tmp_path / "nonportable.ppack"
    _write_pack(
        pack_path,
        [(nonportable_name, b"content")],
        categories={"plugins": ["demo"]},
    )

    manifest, categories = PackService().preview_pack(str(pack_path))

    assert manifest is None
    assert categories == {}


def test_preview_rejects_symbolic_link_member(tmp_path: Path) -> None:
    pack_path = tmp_path / "symlink.ppack"
    link = zipfile.ZipInfo("plugins/demo/link")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    _write_pack(
        pack_path,
        [(link, b"../../outside")],
        categories={"plugins": ["demo"]},
    )

    manifest, categories = PackService().preview_pack(str(pack_path))

    assert manifest is None
    assert categories == {}


def test_preview_rejects_high_compression_ratio(tmp_path: Path) -> None:
    pack_path = tmp_path / "compression-bomb.ppack"
    _write_pack(
        pack_path,
        [("prompts/prompts.json", b"A" * (1024 * 1024))],
        categories={"prompts": ["large"]},
    )

    manifest, categories = PackService().preview_pack(str(pack_path))

    assert manifest is None
    assert categories == {}


def test_validator_enforces_member_count_budget(tmp_path: Path) -> None:
    pack_path = tmp_path / "too-many.ppack"
    _write_pack(pack_path, [("themes/one.json", b"{}")])

    with zipfile.ZipFile(pack_path) as archive:
        with pytest.raises(UnsafeArchiveError, match="too many entries"):
            validate_archive(pack_path, archive, limits=ArchiveLimits(max_members=1))


def test_valid_plugin_import_is_staged_and_replaces_stale_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack_path = tmp_path / "valid.ppack"
    plugins_root = tmp_path / "plugins"
    existing = plugins_root / "demo"
    existing.mkdir(parents=True)
    (existing / "plugin.py").write_text("VERSION = 'old'", encoding="utf-8")
    (existing / "stale.py").write_text("STALE = True", encoding="utf-8")
    _write_pack(
        pack_path,
        [
            ("plugins/demo/plugin.py", b"VERSION = 'new'"),
            ("plugins/demo/lib/helper.py", b"VALUE = 42"),
        ],
        categories={"plugins": ["demo"]},
    )
    monkeypatch.setattr(pack_service_module, "_plugins_dir", lambda: str(plugins_root))
    service = PackService()

    manifest, categories = service.preview_pack(str(pack_path))
    result = service.import_pack(str(pack_path), {"plugins": ["demo"]})

    assert manifest is not None
    assert [item.item_id for item in categories["plugins"]] == ["demo"]
    assert result == {"plugins": 1}
    assert (existing / "plugin.py").read_text(encoding="utf-8") == "VERSION = 'new'"
    assert (existing / "lib" / "helper.py").read_text(encoding="utf-8") == "VALUE = 42"
    assert not (existing / "stale.py").exists()
    assert not list(plugins_root.glob(".ppack-import-*"))


def test_export_preview_import_round_trip_for_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_plugins = tmp_path / "source-plugins"
    source_plugin = source_plugins / "round_trip"
    source_plugin.mkdir(parents=True)
    (source_plugin / "plugin.py").write_text("VALUE = 7", encoding="utf-8")
    (source_plugin / "resource.txt").write_text("resource", encoding="utf-8")
    pack_path = tmp_path / "round-trip.ppack"
    monkeypatch.setattr(pack_service_module, "_plugins_dir", lambda: str(source_plugins))
    exporter = PackService()

    exporter.export_pack(
        str(pack_path), {"plugins": ["round_trip"]}, name="Round Trip"
    )
    manifest, categories = exporter.preview_pack(str(pack_path))

    destination_plugins = tmp_path / "destination-plugins"
    monkeypatch.setattr(
        pack_service_module, "_plugins_dir", lambda: str(destination_plugins)
    )
    result = PackService().import_pack(
        str(pack_path), {"plugins": ["round_trip"]}
    )

    assert manifest is not None and manifest.name == "Round Trip"
    assert [item.item_id for item in categories["plugins"]] == ["round_trip"]
    assert result == {"plugins": 1}
    assert (destination_plugins / "round_trip" / "plugin.py").read_text(
        encoding="utf-8"
    ) == "VALUE = 7"
    assert (destination_plugins / "round_trip" / "resource.txt").read_text(
        encoding="utf-8"
    ) == "resource"


def test_incomplete_plugin_does_not_replace_existing_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack_path = tmp_path / "incomplete.ppack"
    plugins_root = tmp_path / "plugins"
    existing = plugins_root / "demo"
    existing.mkdir(parents=True)
    (existing / "plugin.py").write_text("VERSION = 'old'", encoding="utf-8")
    _write_pack(
        pack_path,
        [("plugins/demo/readme.txt", b"missing the required entrypoint")],
        categories={"plugins": ["demo"]},
    )
    monkeypatch.setattr(pack_service_module, "_plugins_dir", lambda: str(plugins_root))

    result = PackService().import_pack(str(pack_path), {"plugins": ["demo"]})

    assert result == {}
    assert (existing / "plugin.py").read_text(encoding="utf-8") == "VERSION = 'old'"
    assert not (existing / "readme.txt").exists()
    assert not list(plugins_root.glob(".ppack-import-*"))


def test_directory_publication_rolls_back_all_prior_replacements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staging = tmp_path / "staging"
    destination = tmp_path / "plugins"
    for name in ("alpha", "beta"):
        (staging / name).mkdir(parents=True)
        (staging / name / "plugin.py").write_text(f"NEW = {name!r}", encoding="utf-8")
        (destination / name).mkdir(parents=True)
        (destination / name / "plugin.py").write_text(f"OLD = {name!r}", encoding="utf-8")

    real_replace = os.replace

    def fail_second_publish(source, target):
        if Path(source) == staging / "beta" and Path(target) == destination / "beta":
            raise OSError("simulated publication failure")
        real_replace(source, target)

    monkeypatch.setattr(archive_safety.os, "replace", fail_second_publish)

    with pytest.raises(OSError, match="simulated publication failure"):
        publish_staged_directories(staging, destination, ["alpha", "beta"])

    assert (destination / "alpha" / "plugin.py").read_text(encoding="utf-8") == "OLD = 'alpha'"
    assert (destination / "beta" / "plugin.py").read_text(encoding="utf-8") == "OLD = 'beta'"
