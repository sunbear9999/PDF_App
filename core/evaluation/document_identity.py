"""What a PDF says about itself: its own DOI, year, journal and licence. Read from the file, never looked up.

A paper downloaded from a university repository has a cover page with the repository's own DOI and a file
made on the day of the download. So the publisher's records inside the file count first, then a
"published in" line, and only then the first DOI on a page or the date the file was made.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from core.evaluation.identifiers import normalize_doi

FIRST_PAGES = 3
_DOI_TEXT = re.compile(r"10\.\d{4,9}/[-‐-―._;()/:A-Z0-9]+", re.I)
_XMP_DOI = re.compile(r"<(?:prism:doi|crossmark:DOI|pdfx:doi|dc:identifier)[^>]*>\s*([^<]*10\.\d{4,9}/[^<]+)", re.I)
_XMP_YEAR = re.compile(r"<(?:prism:(?:publicationDate|coverDate|coverDisplayDate)|crossmark:MajorVersionDate)[^>]*>[^<]*?((?:19|20)\d\d)", re.I)
_XMP_JOURNAL = re.compile(r"<prism:publicationName[^>]*>\s*([^<]+)", re.I)
_PUBLISHED_IN = re.compile(r"(?:originally\s+)?published\s+(?:in|as|version)\b", re.I)
_YEAR_LINES = (
    re.compile(r"\b(?:first\s+)?published(?:\s+online)?\s*:?[^\n]{0,30}?\b((?:19|20)\d\d)\b", re.I),
    re.compile(r"\bpublication\s+date\s*:?\s*[^\n]{0,20}?\b((?:19|20)\d\d)\b", re.I),
    re.compile(r"\(((?:19|20)\d\d)\)\s*\d+\s*:\s*\d+"),                 # "(2021) 12:6763"
    re.compile(r"\b((?:19|20)\d\d)\s*,\s*\d+\s*(?:\(\d+\)\s*)?,\s*\w?\d+"),     # "Climate 2020, 8, 12"
    re.compile(r"©[^\n]{0,40}?\b((?:19|20)\d\d)\b"),
)
_LICENCE = re.compile(r"creative\s+commons(?:[^.]|\.(?=\w)){0,120}|\bCC[ -](?:BY|0)(?:[ -](?:NC|SA|ND))*(?:\s*\d\.\d)?", re.I)


def own_dois(doc: Any) -> List[str]:
    """DOIs the file states for itself, the published version first. Empty when it does not say."""
    meta, first = doc.metadata or {}, doc[0].get_text() if len(doc) else ""
    stated = [match for match in _XMP_DOI.findall(_xmp(doc))]
    stated += _DOI_TEXT.findall(" ".join(str(meta.get(key) or "") for key in ("subject", "keywords", "title")))
    for line in _PUBLISHED_IN.finditer(first):
        stated += _DOI_TEXT.findall(first[line.end():line.end() + 300])[:1]
    return list(dict.fromkeys(filter(None, map(normalize_doi, stated))))


def document_doi(doc: Any) -> str:
    """The best DOI for the document: what it states, else the first one printed on its first pages."""
    stated = own_dois(doc)
    if stated:
        return stated[0]
    for page in range(min(FIRST_PAGES, len(doc))):
        found = _DOI_TEXT.search(doc[page].get_text())
        if found:
            return normalize_doi(found.group(0))
    return ""


def publication_year(doc: Any) -> str:
    found = _XMP_YEAR.search(_xmp(doc))
    if found:
        return found.group(1)
    text = "\n".join(doc[page].get_text() for page in range(min(FIRST_PAGES, len(doc))))
    for pattern in _YEAR_LINES:
        found = pattern.search(text)
        if found:
            return found.group(1)
    made = str((doc.metadata or {}).get("creationDate") or "")[2:6]
    return made if made.isdigit() else ""


def journal(doc: Any) -> str:
    found = _XMP_JOURNAL.search(_xmp(doc))
    if found:
        return found.group(1).strip()
    subject = str((doc.metadata or {}).get("subject") or "")
    name = re.split(r",?\s*doi\s*:", subject, maxsplit=1, flags=re.I)[0].strip()
    return name if name != subject.strip() else ""


def licence_statement(doc: Any) -> Dict[str, Any]:
    """{"page", "text"} of the most exact Creative Commons statement in the file, or {}."""
    best: Dict[str, Any] = {}
    for number in range(len(doc)):
        text = re.sub(r"\s+", " ", doc[number].get_text())
        for match in _LICENCE.finditer(text):
            found = match.group(0).strip()
            if not best or (re.search(r"\d\.\d", found) and not re.search(r"\d\.\d", best["text"])):
                best = {"page": number + 1, "text": found}
    return best


def _xmp(doc: Any) -> str:
    try:
        return doc.get_xml_metadata() or ""
    except (RuntimeError, ValueError):
        return ""
