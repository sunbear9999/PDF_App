"""Open a reference's DOI in the user's browser. Papyrus itself never fetches it, and only a click opens it."""
from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import quote

from core.evaluation.identifiers import normalize_doi

LABEL = "Open DOI"
NO_DOI = "No DOI was found for this reference."


def doi_url(value: Any) -> str:
    """The doi.org address, or "" when the value holds no valid DOI."""
    doi = normalize_doi(value)
    return "https://doi.org/" + quote(doi, safe="/:;()") if doi else ""


def tooltip(value: Any) -> str:
    url = doi_url(value)
    return f"{LABEL} — opens {url} in your browser (needs the internet)" if url else NO_DOI


def open_doi(value: Any) -> bool:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    url = doi_url(value)
    return bool(url) and QDesktopServices.openUrl(QUrl(url))


def row_doi(row: Mapping[str, Any] | None) -> str:
    """The DOI stored with a bibliography entry."""
    return normalize_doi(((row or {}).get("metadata") or {}).get("doi"))
