"""Interface icons are drawn from bundled files, so no control depends on an emoji font."""
import ast
import re
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTextBrowser, QToolBar

from gui.icons import FILES, SYMBOLS, icon, icon_name, resolve, set_help_markdown, split_symbol, with_icon
from gui.icons.registry import lucide_files

ROOT = Path(__file__).resolve().parents[2]
SYMBOL = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u25A0-\u25FF\u23E0-\u23FF\u2139\u24D8\uFE0F]")
# These read or write to-do text, or text found in documents; the marks are data there.
DATA_FILES = {"core/services/todo/items.py", "core/services/todo/exporting.py", "core/engine/steps/todo_step.py",
              "gui/docks/todo/todo_dock.py", "gui/icons/registry.py"}
DATA_FOLDERS = ("core/services/extraction/", "core/services/intelligence/argument_role_policy")
PROSE = "\u2605"            # the star named in a sentence; ordinary text fonts have it


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _strings(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    return [(n.lineno, n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


def test_no_emoji_in_interface_text():
    found = []
    for folder in ("gui", "core", "plugins", "web/server"):
        for path in (ROOT / folder).rglob("*.py"):
            name = path.relative_to(ROOT).as_posix()
            if name in DATA_FILES or name.startswith(DATA_FOLDERS):
                continue
            found += [f"{name}:{line}: {text[:60]!r}" for line, text in _strings(path)
                      if SYMBOL.search(text.replace(PROSE, ""))]
    assert not found, "Use an icon name (gui/icons/registry.py) instead of an emoji:\n" + "\n".join(found)


def test_every_icon_has_a_file_and_every_file_is_used(app):
    folder = ROOT / "assets/icons/lucide"
    assert {p.name for p in folder.glob("*.svg")} == lucide_files() and (folder / "LICENSE").is_file()
    assert all(not icon(name).pixmap(16, 16).isNull() for name in FILES)


def test_help_topics_name_known_icons_and_draw_them(app):
    text = "".join(path.read_text(encoding="utf-8") for path in (ROOT / "core/help/content/topics").glob("*.yaml"))
    assert not SYMBOL.search(text.replace(PROSE, ""))
    names = set(re.findall(r"\{icon:(\w+)\}", text))
    assert names and all(name in FILES for name in names)
    browser = QTextBrowser()
    set_help_markdown(browser, "Click **{icon:save} Save** or {icon:nothing}.")
    assert "Save" in browser.toPlainText() and "icon:" not in browser.toPlainText()


def test_help_icons_are_drawn_and_not_blank(app):
    """A picture that cannot be found is drawn as a white sheet."""
    def look(text):
        browser = QTextBrowser()
        browser.resize(200, 60)
        browser.setStyleSheet("background: #202020; color: #ff0000;")
        browser.show()
        app.processEvents()
        set_help_markdown(browser, text)
        app.processEvents()
        image = browser.grab().toImage()
        browser.close()
        colours = [image.pixelColor(x, y) for x in range(4, 40) for y in range(4, 30)]
        return sum(c.red() > 150 and c.green() < 90 for c in colours), sum(c.green() > 200 for c in colours)
    red, white = look("{icon:save}")
    assert red > 5 and white == 0


def test_old_symbols_from_plugins_and_projects_still_give_icons(app):
    assert split_symbol("\U0001F4BE Save") == ("save", "Save") and resolve("\u2696\ufe0f") == "balance"
    assert all(name in FILES for name in SYMBOLS.values())
    unknown = with_icon(QPushButton(), "\U0001F9FF", "Amulet")
    assert unknown.text() == "\U0001F9FF Amulet" and icon_name(unknown) == ""


def test_icon_only_toolbar_actions_keep_their_name(app):
    from gui.components.icon_buttons import iconize
    bar = QToolBar()
    action = bar.addAction("Undo decision")
    iconize(action, "undo", "Undo decision")
    assert action.text() == "Undo decision" and not action.icon().isNull()
    assert bar.widgetForAction(action).accessibleName() == "Undo decision"
    assert isinstance(action, QAction)


def test_label_icons_leave_the_text_alone(app):
    label = with_icon(QLabel("Ready"), "success")
    assert label.text() == "Ready" and label.contentsMargins().left() > 0
    with_icon(label, "", "Waiting")
    assert label.text() == "Waiting" and label.contentsMargins().left() == 0


def test_icons_are_sharp_on_scaled_screens():
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QApplication
    from gui.icons import icon
    app = QApplication.instance() or QApplication([])
    for scale in (1.0, 1.25, 1.5, 2.0):
        image = icon("document").pixmap(QSize(16, 16), scale)
        assert image.width() == round(16 * scale) and image.devicePixelRatio() == scale
    del app
