"""Pictures in help pages and walkthrough steps, and the categories file."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor, QImage, QTextDocument
from PySide6.QtWidgets import QApplication, QLabel, QTextBrowser

from core.help import categories, markup
from core.help.models import HelpTopic
from gui.help.help_images import HelpText, Picture, add_images

APP = QApplication.instance() or QApplication([])
TEXT = "Before.\n\n![The board](image:board.png?width=200)\n\nAfter."


@pytest.fixture
def pictures(tmp_path, monkeypatch):
    monkeypatch.setattr(markup, "IMAGES_DIR", str(tmp_path))
    image = QImage(800, 400, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    image.save(str(tmp_path / "board.png"))
    return tmp_path


def test_only_names_of_pictures_in_the_folder_are_opened(pictures):
    (pictures.parent / "secret.png").write_bytes((pictures / "board.png").read_bytes())
    assert markup.image_path("board.png") == str(pictures / "board.png")
    for name in ("../secret.png", "/etc/passwd", "none.png", "", "board.exe"):
        assert not markup.image_path(name), name
    assert list(markup.missing_images(TEXT + " ![x](image:gone.png)")) == ["gone.png"]


def test_a_picture_is_a_part_of_the_step_text(pictures):
    text = HelpText()
    text.resize(150, 400)
    text.setText(TEXT)
    kinds = [type(text.layout().itemAt(n).widget()) for n in range(text.layout().count())]
    assert kinds == [QLabel, Picture, QLabel] and text.text() == TEXT
    picture = text.layout().itemAt(1).widget()
    assert (picture.heightForWidth(150), picture.heightForWidth(900)) == (75, 100)       # shrinks, never grows past its width
    text.setText("![The board](image:gone.png)")
    assert isinstance(text.layout().itemAt(0).widget(), QLabel)


def test_a_page_gets_its_picture_no_wider_than_the_window(pictures):
    browser = QTextBrowser()
    browser.resize(140, 300)
    browser.show()                              # before that it has no size
    APP.processEvents()
    browser.setMarkdown(TEXT)
    add_images(browser, TEXT)
    image = browser.document().resource(QTextDocument.ResourceType.ImageResource, QUrl("image:board.png?width=200"))
    assert 0 < image.width() / image.devicePixelRatio() <= 140


def test_categories_come_from_the_file():
    data = json.loads(Path(categories.CATEGORIES_PATH).read_text(encoding="utf-8"))
    assert list(categories.CATEGORIES) == data["help"] and categories.OTHERS in data["help"]
    strange = HelpTopic(id="p.x", title="t", summary="s", category="Mine", body="b", plugin_id="p")
    assert categories.home_of(strange) == (categories.OTHERS, categories.PLUGINS)
