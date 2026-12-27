"""The seven top-level categories of the Help Center, and where older or plugin topics go."""
from __future__ import annotations

from core.help.models import HelpTopic

GETTING_STARTED = "Getting Started"
SOURCES = "Sources and Reading"
EVIDENCE = "Finding and Connecting Evidence"
METHODS = "Methods and AI Assistance"
WRITING = "Writing and Sharing"
AI_SETUP = "AI Setup and Settings"
SUPPORT = "Advanced and Support"
CATEGORIES = (GETTING_STARTED, SOURCES, EVIDENCE, METHODS, WRITING, AI_SETUP, SUPPORT)

PLUGINS = "Plugins"


def home_of(topic: HelpTopic) -> tuple[str, str]:
    """(category, subcategory). A topic with a category of its own, as plugins register them, is
    kept under Advanced and Support with that name as the subcategory."""
    if topic.category in CATEGORIES:
        return topic.category, topic.subcategory
    return SUPPORT, topic.subcategory or (PLUGINS if topic.plugin_id else topic.category or "More")


def category_order(category: str) -> int:
    return CATEGORIES.index(category) if category in CATEGORIES else len(CATEGORIES)
