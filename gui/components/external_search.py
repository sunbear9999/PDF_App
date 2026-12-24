"""External search engines for a search term (JSTOR, Scholar, …), shared by the search-term
cards in the Research Assistant and the saved term cards in the To-do dock."""
from __future__ import annotations

import urllib.parse
from typing import Any

EXTERNAL_SEARCH_BUTTONS = [
    ("🏛️ JSTOR", "jstor"), ("🎓 Scholar", "scholar"), ("👾 Reddit", "reddit"),
    ("📰 News", "news"), ("🔗 Custom", "custom"),
]
CUSTOM_URL_KEY = "custom_search_url"
DEFAULT_CUSTOM_URL = "https://en.wikipedia.org/w/index.php?search={term}"
_TEMPLATES = {
    "jstor": "https://www.jstor.org/action/doBasicSearch?Query={term}",
    "scholar": "https://scholar.google.com/scholar?q={term}",
    "reddit": "https://www.reddit.com/search/?q={term}",
    "news": "https://news.google.com/search?q={term}",
}


def external_search_url(engine: str, text: str, custom_template: str = DEFAULT_CUSTOM_URL) -> str:
    """The search URL for ``engine`` ("" for an unknown engine or empty text)."""
    if not text:
        return ""
    template = custom_template if engine == "custom" else _TEMPLATES.get(engine, "")
    return template.replace("{term}", urllib.parse.quote_plus(text)) if template else ""


def custom_template(project_manager: Any) -> str:
    getter = getattr(project_manager, "get_metadata", None)
    return getter(CUSTOM_URL_KEY, DEFAULT_CUSTOM_URL) if getter else DEFAULT_CUSTOM_URL


def open_external_search(app_context: Any, engine: str, text: str) -> bool:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    url = external_search_url(engine, text, custom_template(getattr(app_context, "project_manager", None)))
    return bool(url) and QDesktopServices.openUrl(QUrl(url))
