"""The categories of the Help Center and of the guided walkthroughs, in reading order.

They are content: content/categories.json. Pages and walkthroughs name their category as it is written there.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from core.help.models import HelpTopic

log = logging.getLogger(__name__)

CATEGORIES_PATH = os.path.join(os.path.dirname(__file__), "content", "categories.json")
PLUGINS = "Plugins"


def _read() -> dict[str, Any]:
    try:
        with open(CATEGORIES_PATH, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        log.exception("Help categories could not be read: %s", CATEGORIES_PATH)
        return {}


_DATA = _read()
CATEGORIES: tuple[str, ...] = tuple(_DATA.get("help", ())) or ("Help",)
OTHERS: str = _DATA.get("plugin_pages") or CATEGORIES[-1]       # where a page with a category of its own goes
WALKTHROUGH_CATEGORIES: tuple[str, ...] = tuple(_DATA.get("walkthroughs", ()))


def home_of(topic: HelpTopic) -> tuple[str, str]:
    """(category, subcategory). A topic with a category of its own, as plugins register them, is
    kept under ``OTHERS`` with that name as the subcategory."""
    if topic.category in CATEGORIES:
        return topic.category, topic.subcategory
    return OTHERS, topic.subcategory or (PLUGINS if topic.plugin_id else topic.category or "More")


def category_order(category: str) -> int:
    return CATEGORIES.index(category) if category in CATEGORIES else len(CATEGORIES)
