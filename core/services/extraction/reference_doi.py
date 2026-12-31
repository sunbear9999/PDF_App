"""The DOI of one reference: read from its text, checked against the link the PDF puts on it.

A printed DOI may use a typographic hyphen, or be cut where the line ends. It is put together again only
when the next characters can be nothing but its other half. If that stays unclear and no link settles it,
the reference gets no DOI: an empty field is better than an address that leads to another paper.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Sequence, Tuple

from core.evaluation.identifiers import HYPHENS, normalize_doi

_START = re.compile(r"(?<![\d.])10\.\s?\d{4,9}(?:\.\d+)*\s?/\s?", re.I)
_YEAR = re.compile(r"(?:1[5-9]|20)\d{2}$")
_WORD_WITH_DIGITS = re.compile(r"(?=[a-z0-9.\-_/();]*\d)[a-z0-9]+(?:[.\-_/();]+[a-z0-9]+)+", re.I)
_SERIAL_TAIL = re.compile(r"\d{4,5}-[\dx]\b", re.I)          # "s2542-5196(23)" + "00023-2"
_OPEN_END = "-/_(:"
_DOI_HOST = re.compile(r"^https?://(?:(?:dx|www)\.)*doi\b", re.I)
_MAX_PARTS = 4
OWN, TEXT, LINK, BOTH = "own", "text", "link", "text+link"


@dataclass
class PdfDois:
    """What the file itself says: its own DOIs, and the DOI links on each page."""
    own: List[str] = field(default_factory=list)
    links: Dict[int, List[Tuple[Tuple[float, float], str]]] = field(default_factory=dict)


def read_pdf_dois(path: str) -> PdfDois:
    """Read once, in the worker that extracts the citations. An unreadable file gives nothing."""
    import fitz
    from core.evaluation.document_identity import own_dois
    found = PdfDois()
    try:
        with fitz.open(path) as doc:
            found.own = own_dois(doc)
            for number, page in enumerate(doc):
                for link in page.get_links():
                    doi = normalize_doi(link.get("uri")) if re.search(r"doi\.org/", link.get("uri") or "", re.I) else ""
                    if doi:
                        rect = link["from"]
                        middle = ((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)
                        found.links.setdefault(number, []).append((middle, doi))
    except (RuntimeError, ValueError, OSError):
        return PdfDois()
    return found


def text_doi(raw: str) -> Tuple[str, str]:
    """(DOI, part): the DOI when it is certain, and in any case as much of it as the text surely shows."""
    text = unicodedata.normalize("NFKC", raw or "").translate(HYPHENS)
    start = _START.search(text)
    if not start:
        return "", ""
    head = re.sub(r"\s", "", start.group(0))
    body = re.match(r"\S*", text[start.end():]).group(0)
    rest = text[start.end() + len(body):]
    doi, sure = head + body, True
    for _ in range(_MAX_PARTS):
        joined = _next_part(doi, rest)
        if joined is None:
            sure = False
            break
        if not joined:
            break
        doi += joined
        rest = rest.lstrip()[len(joined):]
    known = normalize_doi(doi)
    return (known if sure else ""), known or doi.lower()


def _next_part(doi: str, rest: str) -> Any:
    """The next piece of a DOI that was cut, "" when it was complete, None when that cannot be told."""
    following = re.match(r"\s*(\S*)", rest).group(1)
    new_line = rest[:len(rest) - len(rest.lstrip())].count("\n") > 0
    if not following:
        return None if doi[-1] in _OPEN_END else ""
    if doi[-1] in _OPEN_END:
        return following if following[0].isalnum() else None
    if doi.endswith("."):
        if following[0].isdigit():
            digits = following.rstrip(".,;")
            return None if _YEAR.match(digits) else following
        return following if _WORD_WITH_DIGITS.match(following) and following[0].islower() else ""
    if not new_line:
        return ""
    if doi.endswith(")") and _SERIAL_TAIL.match(following):
        return following
    if following[0] in "./-_" and following[1:2].isalnum():
        return following
    if following[0].islower() and _WORD_WITH_DIGITS.match(following) and not following.lower().startswith(("http", "www", "doi")):
        return following
    return None if following.rstrip(".,;").isdigit() and not _YEAR.match(following.rstrip(".,;")) else ""


def assign_dois(entries: Iterable[Any], blocks: Dict[str, Any], pdf: PdfDois | None = None) -> None:
    """Give every reference the DOI that text and link agree on; never the paper's own."""
    pdf = pdf or PdfDois()
    own = set(pdf.own) or _printed_own(blocks.values())
    placed = _links_by_entry(entries, blocks, pdf)
    for entry in entries:
        sure, part = text_doi(entry.raw_text)
        links = [doi for doi in placed.get(entry.entry_id, []) if doi not in own]
        doi, source = _decide(sure if sure not in own else "", part if part not in own else "", links)
        entry.doi = doi or None
        entry.normalized_keys.pop("doi", None)
        entry.normalized_keys.pop("doi_source", None)
        if doi:
            entry.normalized_keys.update(doi=doi, doi_source=source)
        if entry.url and _DOI_HOST.match(entry.url) or doi and not entry.url:
            entry.url = f"https://doi.org/{doi}" if doi else None


def _decide(sure: str, part: str, links: Sequence[str]) -> Tuple[str, str]:
    links = list(dict.fromkeys(links))
    if sure and sure in links:
        return sure, BOTH
    if part:
        # The link holds the whole DOI and the text only its beginning. Where the link is the shorter
        # one it was cut at the line end itself, and the text is right.
        longer = [doi for doi in links if doi.startswith(part)]
        if len(longer) == 1:
            return longer[0], BOTH
        return (sure, TEXT) if sure else ("", "")
    return (links[0], LINK) if len(links) == 1 else ("", "")


def _links_by_entry(entries: Iterable[Any], blocks: Dict[str, Any], pdf: PdfDois) -> Dict[str, List[str]]:
    from core.services.extraction.native_reference_links import target_index
    placed: Dict[str, List[str]] = {}
    if not pdf.links:
        return placed
    lines = target_index(entries, blocks)
    for page, links in pdf.links.items():
        for (x, y), doi in links:
            on = {entry.entry_id for entry, rect in lines.get(page, [])
                  if rect[0] - 1 <= x <= rect[2] + 1 and rect[1] <= y <= rect[3]}
            if len(on) == 1:                 # a link between two references belongs to neither
                placed.setdefault(on.pop(), []).append(doi)
    return placed


def _printed_own(blocks: Iterable[Any]) -> set:
    """The file does not state its DOI: the first one printed on its first pages, outside the references."""
    paged = sorted((b for b in blocks if b.page_num is not None and b.block_type != "bibliography"
                    and b.structure.get("region") != "references"), key=lambda b: b.page_num)
    first = paged[0].page_num if paged else 0
    for block in paged:
        if block.page_num > first + 1:
            break
        doi = text_doi(block.exact_text)[0]
        if doi:
            return {doi}
    return set()
