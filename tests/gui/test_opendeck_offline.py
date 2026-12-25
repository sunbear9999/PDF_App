"""OpenDeck keeps decks, exports and presents them, and asks no other computer for anything."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DECK = ROOT / "assets" / "opendeck"
RUN = [sys.executable, str(ROOT / "tests" / "fixtures" / "opendeck_run.py")]


def environment(home):
    env = {**os.environ, "HOME": str(home), "PAPYRUS_DATA_DIR": str(home / "data"), "PYTHONPATH": str(ROOT),
           "QT_QPA_PLATFORM": "offscreen", "QTWEBENGINE_DISABLE_SANDBOX": "1"}
    env.pop("DISPLAY", None)
    return env


def run(phase, home, files):
    done = subprocess.run([*RUN, phase, str(files)], capture_output=True, text=True, timeout=100, env=environment(home), cwd=ROOT)
    assert done.returncode == 0, done.stdout[-800:] + done.stderr[-1500:]
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def used(tmp_path_factory):
    home, files = tmp_path_factory.mktemp("home"), tmp_path_factory.mktemp("files ü")
    return run("first", home, files), run("again", home, files), files, home


def test_a_deck_is_still_there_after_a_restart(used):
    first, again, _files, _home = used
    assert first["kept"] and again["kept"]
    (name, slides, font), = again["decks"]
    assert slides == first["slides"] == 14 and "Playfair Display" in font


def test_presenting_and_the_exported_file_need_no_network(used):
    first, _again, files, _home = used
    for deck in (first["presented"], first["exported"]):
        assert deck["slides"] == 14 and deck["text"] and not deck["outside"]
        assert "Playfair Display" in deck["fonts"] and any("Awesome" in font for font in deck["fonts"])
        assert "Font Awesome" in deck["icon"] and deck["grid"] == "flex"
    page = next(files.glob("*.html")).read_text(encoding="utf-8")
    loaded = re.findall(r"""(?:src|href)=["']?(https?://[^"' >]+)|url\(["']?(https?://[^)"']+)|@import""", page)
    assert not loaded and "SIL Open Font License" in page and "Chris Glaske" in page
    assert json.loads(next(files.glob("*.odeck")).read_text(encoding="utf-8"))["data"]["slides"][13]["title"] == "Prüfung 日本"


def test_only_the_photo_button_opens_the_way_out(used):
    first = used[0]
    assert first["other_site"] == "refused" and not first["errors"]
    assert not first["photo_before_click"] and not first["other_site_after_click"] and not first["private_file"]


def test_questions_and_web_links_reach_the_user(used):
    link, question = used[0]["asked"][:2]
    assert link.startswith("https://github.com/") and "Permanently delete" in question
    assert used[1]["decks"], "answering no keeps the deck"


def test_a_second_window_does_not_touch_the_decks_of_the_first(tmp_path):
    files = tmp_path / "files"
    files.mkdir()
    holder = subprocess.Popen([*RUN, "first", str(files), str(tmp_path / "x.png"), "stay"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=environment(tmp_path), cwd=ROOT)
    try:
        assert any('"ready"' in line for line in iter(holder.stdout.readline, ""))
        assert run("second", tmp_path, files) == {"kept": False, "decks": [], "errors": []}
        holder.communicate("\n", timeout=30)
    finally:
        holder.kill()
    assert len(run("again", tmp_path, files)["decks"]) == 1


def test_no_bundled_page_or_script_loads_from_another_site():
    allowed = re.compile(r"https://(github\.com/chrisglaske/opendeck|opendeck\.work|picsum\.photos|fastly\.picsum\.photos|tailwindcss\.com|"
                         r"fontawesome\.com|openfontlicense\.org)|http://www\.w3\.org/")
    for path in [DECK / "index.html", DECK / "styles.css", *DECK.glob("js/*.js"), *DECK.glob("vendor/**/*.css")]:
        text = path.read_text(encoding="utf-8")
        strange = [url for url in re.findall(r"https?://[^\s\"'`<>)]+", text) if not allowed.match(url)]
        assert not strange, (path.name, strange)
    page = (DECK / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"<(?:script|link)[^>]+(?:src|href)=\"https?://(?!opendeck\.work/\")", page)
    assert "unsafe-eval" not in page
    editor = (DECK / "js" / "editor.js").read_text(encoding="utf-8")
    assert editor.count(">Random photo (online)<") == editor.count('onclick="injectRandomImage(')


def test_changed_files_say_so_and_licences_are_there():
    upstream = [DECK / "index.html", DECK / "styles.css", *(DECK / "js" / f"{name}.js" for name in ("editor", "export", "storage", "ui"))]
    for path in upstream:
        head = path.read_text(encoding="utf-8")[:700]
        assert "Changed for Papyrus: 2026-" in head and "Chris Glaske" in head and "AGPL-3.0" in head, path.name
    for name in ("js/template_builder.js", "js/offline_assets.js"):
        assert "not of the original OpenDeck. Added 2026-" in (DECK / name).read_text(encoding="utf-8")
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in (DECK / "LICENSE").read_text(encoding="utf-8")
    assert (DECK / "vendor" / "fontawesome" / "LICENSE.txt").is_file()
    for folder in (path for path in (DECK / "vendor" / "fonts").iterdir() if path.is_dir()):
        assert "SIL OPEN FONT LICENSE Version 1.1" in (folder / "LICENSE.txt").read_text(encoding="utf-8")
