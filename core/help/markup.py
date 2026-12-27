"""What help pages may contain besides Markdown.

``{ui:Filter Context}``   the name of something on screen; a test checks that it exists
``{icon:save}``           a drawing (gui/icons)
``<!-- more -->``         what follows is folded under "More detail"
``[text](topic:core.x)``  also ``tutorial:``, ``settings:<AI Setup item>``, ``dock:<id>`` and https links
Nothing in a page can run code: a link outside this list does nothing.
"""
from __future__ import annotations

import re

UI_LABEL = re.compile(r"\{ui:([^}]+)\}")
MORE = "<!-- more -->"
LINK = re.compile(r"\]\((\w+):([^)\s]+)\)")
SCHEMES = frozenset({"topic", "tutorial", "walkthrough", "settings", "dock", "https"})


def split(body: str) -> tuple[str, str]:
    """(short part, more detail)"""
    short, _, more = body.partition(MORE)
    return short.strip(), more.strip()


def show_labels(text: str) -> str:
    return UI_LABEL.sub(r"**\1**", text)
