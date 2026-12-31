"""What help pages may contain besides Markdown.

``{ui:Filter Context}``   the name of something on screen; a test checks that it exists
``{icon:save}``           a drawing (gui/icons)
``<!-- more -->``         what follows is folded under "More detail"
``[text](topic:core.x)``  also ``tutorial:``, ``settings:<AI Setup item>``, ``dock:<id>`` and https links
``![what it shows](image:board.png?width=400)``  a picture from content/images; the width may be left out
Nothing in a page can run code: a link outside this list does nothing.
"""
from __future__ import annotations

import os
import re

UI_LABEL = re.compile(r"\{ui:([^}]+)\}")
MORE = "<!-- more -->"
LINK = re.compile(r"\]\((?!image:)(\w+):([^)\s]+)\)")
IMAGE = re.compile(r"!\[([^\]]*)\]\(image:([\w.-]+)(?:\?width=(\d{1,4}))?\)")
IMAGE_SCHEME = "image:"
IMAGES_DIR = os.path.join(os.path.dirname(__file__), "content", "images")
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
SCHEMES = frozenset({"topic", "tutorial", "walkthrough", "settings", "dock", "https"})


def split(body: str) -> tuple[str, str]:
    """(short part, more detail)"""
    short, _, more = body.partition(MORE)
    return short.strip(), more.strip()


def show_labels(text: str) -> str:
    return UI_LABEL.sub(r"**\1**", text)


def image_path(name: str) -> str:
    """The file of a picture, or "" when there is none. A name cannot lead out of the folder."""
    path = os.path.join(IMAGES_DIR, name)
    return path if name == os.path.basename(name) and name.lower().endswith(IMAGE_TYPES) and os.path.isfile(path) else ""


def pieces(text: str) -> list[str | tuple[str, str, int]]:
    """Text and pictures in turn, for places that show a picture as a widget: (alt, name, width or 0)."""
    found, start = [], 0
    for match in IMAGE.finditer(text):
        found += [text[start:match.start()], (match.group(1), match.group(2), int(match.group(3) or 0))]
        start = match.end()
    return [piece for piece in [*found, text[start:]] if not isinstance(piece, str) or piece.strip()]


def missing_images(text: str) -> list[str]:
    return [match.group(2) for match in IMAGE.finditer(text) if not image_path(match.group(2))]
