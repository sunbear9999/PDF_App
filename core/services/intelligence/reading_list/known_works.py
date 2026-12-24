"""Is a recommended work already in the project (or a plugin's library)?

Project works come from the ``citations`` table (citation metadata the user or
an import gave each source) and from source titles. A work matches by DOI, or
by title (fuzzy ≥ ``TITLE_CUTOFF``) with the same year when both have one.
Plugins answer for their own libraries through ``KnownWorkRegistry``.
"""
from __future__ import annotations

import re
import sqlite3
from typing import Any, Dict, List, Optional

from core.registries.known_work_registry import KnownWorkRegistry, default_registry

TITLE_CUTOFF = 92
MIN_TITLE_CHARS = 12


def norm_title(title: Any) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", str(title or "").casefold()).split())


def norm_doi(doi: Any) -> str:
    text = str(doi or "").strip().casefold()
    return re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", text)


class KnownWorks:
    """Built once per Reading list build from the project's own records."""

    def __init__(self, conn, sources: List[Dict[str, Any]], registry: Optional[KnownWorkRegistry] = None) -> None:
        self.registry = registry or default_registry()
        self.dois: Dict[str, str] = {}
        self.titles: List[tuple] = []          # (normalised title, year, badge)
        for source in sources:
            title = norm_title(source.get("title"))
            if len(title) >= MIN_TITLE_CHARS:
                self.titles.append((title, "", "In project"))
        try:
            rows = conn.execute("SELECT title, year, doi, source_provider FROM citations").fetchall()
        except sqlite3.Error:
            rows = []
        for title, year, doi, provider in rows:
            badge = "In project (Zotero)" if str(provider or "").casefold() == "zotero" else "In project"
            if norm_doi(doi):
                self.dois[norm_doi(doi)] = badge
            if len(norm_title(title)) >= MIN_TITLE_CHARS:
                self.titles.append((norm_title(title), str(year or "")[:4], badge))

    def badge(self, work: Dict[str, Any]) -> str:
        doi = norm_doi(work.get("doi"))
        if doi and doi in self.dois:
            return self.dois[doi]
        title, year = norm_title(work.get("title")), str(work.get("year") or "")[:4]
        if len(title) >= MIN_TITLE_CHARS and self.titles:
            from rapidfuzz import fuzz
            for known, known_year, badge in self.titles:
                if year and known_year and year != known_year:
                    continue
                if fuzz.token_sort_ratio(title, known) >= TITLE_CUTOFF:
                    return badge
        return self.registry.badge({key: work.get(key) for key in ("title", "authors", "year", "doi")})
