"""What the installer and the build promise, checked without building."""
import ast
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from core.version import __version__

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "release"))
import make_notices  # noqa: E402

SPEC = (ROOT / "main.spec").read_text(encoding="utf-8")
SCRIPT = (ROOT / "release" / "windows" / "papyrus.iss").read_text(encoding="utf-8")


def test_every_requirement_has_licence_information(tmp_path):
    packages = make_notices.write(str(tmp_path / "notices.txt"))
    text = (tmp_path / "notices.txt").read_text(encoding="utf-8")
    assert {"pyside6", "pymupdf", "chromadb"} <= set(packages)
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in text and "GNU AFFERO GENERAL PUBLIC LICENSE" in text


def test_notices_hold_the_full_text_of_everything_else():
    text = (ROOT / "THIRD_PARTY_NOTICES.txt").read_text(encoding="utf-8")
    for heading, path in make_notices.OTHER_TEXTS.items():
        assert heading in text and (ROOT / path).read_text(encoding="utf-8").strip() in text, heading
    for part in ("Copyright (c) 2017-2024, Slab",
                 "Princeton University", "Reserved Font Name", "Kevin Atkinson", "fast-diff 1.3.0", "parchment 3.0.0"):
        assert part in text, part
    for line in make_notices.data_lines():
        assert line in text, "run release/make_notices.py after a data update"


def published_files():
    listed = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT, capture_output=True, text=True)
    return [str(ROOT / name) for name in listed.stdout.split("\0") if name and (ROOT / name).is_file()]


def test_the_release_holds_no_restricted_data():
    files = published_files()
    assert any(path.endswith("openalex_journals.sqlite") for path in files), "the data files are part of the release"
    assert make_notices.restricted_files(files) == []
    assert not [path for path in files if path.endswith((".pdfproj", ".ppack", ".odeck"))], "no one's projects are published"


def test_restricted_data_stops_the_build(tmp_path):
    hidden = tmp_path / "harmless.sqlite"
    db = sqlite3.connect(hidden)
    db.execute("CREATE TABLE sjr (title TEXT)")
    db.close()
    for path in (hidden, tmp_path / "metrics.db", tmp_path / "scimagojr 2025.csv"):
        with pytest.raises(SystemExit, match="may not be published"):
            make_notices.check_files([str(path)])


def test_the_build_checks_data_and_the_installer_test_checks_it_offline():
    assert "make_notices.check_files(" in SPEC and "('assets', 'assets')" in SPEC
    workflow = (ROOT / ".github" / "workflows" / "windows.yml").read_text(encoding="utf-8")
    script = (ROOT / "release" / "windows" / "test_installer.ps1").read_text(encoding="utf-8")
    assert "release/build_data.py --check" in workflow and "New-NetFirewallRule" in script
    assert all(name in script for name in ("openalex_journals.sqlite", "doaj_journals.sqlite", "retraction_watch.sqlite"))


def test_a_package_that_may_not_be_shipped_stops_the_build(monkeypatch):
    monkeypatch.setattr(make_notices, "bundled_packages", lambda modules: {"pymupdf-layout", "stranger"})
    with pytest.raises(SystemExit, match="stranger"):
        make_notices.check_bundle(["pymupdf.layout.x"])


def test_licence_and_notices_are_in_the_repository():
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in (ROOT / "LICENSE").read_text(encoding="utf-8")[:200]
    assert (ROOT / "THIRD_PARTY_NOTICES.txt").stat().st_size > 10_000


def test_build_is_one_plain_folder():
    ast.parse(SPEC)
    assert "exclude_binaries=True" in SPEC and "COLLECT(" in SPEC
    assert "upx=True" not in SPEC and "'pyarmor'" in SPEC.split("excludes = ")[1].split("]")[0]
    assert "pyarmor" not in (ROOT / "requirements.txt").read_text(encoding="utf-8")


def test_installer_keeps_user_data():
    assert "PrivilegesRequired=lowest" in SCRIPT and "AppId={{7E0B7B0E-5C1B-4E0C-9B63-0A6B1B9C5D21}" in SCRIPT
    assert re.findall(r"^Type: .*$", SCRIPT, re.M) == ['Type: filesandordirs; Name: "{app}\\_internal"']
    assert "not UninstallSilent()" in SCRIPT and "MB_DEFBUTTON2" in SCRIPT


def test_a_double_clicked_project_reaches_the_program(tmp_path, monkeypatch):
    from main import project_to_open
    assert r'""{app}\Papyrus.exe"" ""%1""' in SCRIPT and "ChangesAssociations=yes" in SCRIPT
    monkeypatch.chdir(tmp_path)
    file = tmp_path / "My Tést.pdfproj"
    assert project_to_open([str(file)]) == project_to_open([file.name]) == project_to_open([file.as_uri()]) == str(file)
    assert project_to_open([]) == project_to_open(["--style", "fusion"]) == ""


def test_exe_details_and_icon(tmp_path):
    import make_windows_files
    from PIL import Image
    icon, details = make_windows_files.make(str(tmp_path))
    assert (256, 256) in Image.open(icon).info["sizes"] and (16, 16) in Image.open(icon).info["sizes"]
    assert f"'{__version__}'" in Path(details).read_text(encoding="utf-8")


def test_no_code_turns_certificate_checks_off():
    risky = re.compile(r"_create_unverified_context|verify\s*=\s*False|CERT_NONE")
    for folder in ("core", "gui", "plugins", "release"):
        for path in (ROOT / folder).rglob("*.py"):
            assert not risky.search(path.read_text(encoding="utf-8")), path


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux menu entry")
def test_linux_menu_entry(tmp_path):
    program = tmp_path / "app" / "Papyrus"
    (tmp_path / "app" / "_internal").mkdir(parents=True)
    (tmp_path / "app" / "_internal" / "icon.png").write_bytes(b"png")
    program.write_text("#!/bin/sh\n")
    program.chmod(0o755)
    (tmp_path / "app" / "installer.py").write_text((ROOT / "installer.py").read_text(encoding="utf-8"), encoding="utf-8")
    environment = {**os.environ, "XDG_DATA_HOME": str(tmp_path / "share")}
    command = [sys.executable, str(tmp_path / "app" / "installer.py")]
    subprocess.run(command, env=environment, check=True)
    entry = tmp_path / "share" / "applications" / "papyrus_research.desktop"
    text = entry.read_text(encoding="utf-8")
    assert f'Exec="{program}" %f' in text and "MimeType=application/x-papyrus-project;" in text
    project_type = tmp_path / "share" / "mime" / "packages" / "papyrus_research.xml"
    assert "*.pdfproj" in project_type.read_text(encoding="utf-8")
    subprocess.run([*command, "--remove"], env=environment, check=True)
    assert not entry.exists() and not project_type.exists() and program.exists()
