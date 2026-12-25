"""Read a PDF's bibliography for a source evaluation when ingestion has not stored its citations."""
from __future__ import annotations

import re
from typing import Dict, List

import fitz

_STANDALONE_NUMBER_LINE = re.compile(r"(?m)^(\d{1,3})\.\n(?=\S)")
_NUMERIC_ENTRY_START = re.compile(r"^\d{1,3}\. ")
_PAGE_HEADER_RE = re.compile(r"\b\d+\s+of\s+\d+\b")


def _journal_from_raw_bib(raw: str) -> str:
    """Extract journal name from a raw bibliography string.

    For the typical academic format "Authors. Title. Journal Year, vol, pages."
    the journal appears immediately before the year.  We find the last ". "
    boundary before the year and take the text that follows.

    This is best-effort — abbreviated journal names with dots (e.g.
    "Lancet Reg. Health Eur.") may return only the last component.
    """
    if not raw:
        return ""
    try:
        clean = re.sub(r"\[[A-Za-z ]+\]", "", raw).strip()
        year_m = re.search(r"\b(?:18|19|20)\d{2}\b", clean)
        if not year_m:
            return ""
        before_year = clean[: year_m.start()].rstrip(", ")
        last_period = before_year.rfind(". ")
        if last_period >= 0:
            candidate = before_year[last_period + 2 :].strip(". ,;:")
        else:
            candidate = before_year.strip(". ,;:")
        return candidate[:100] if 2 <= len(candidate) <= 100 else ""
    except Exception:
        return ""


def _collapse_numeric_continuations(bib_text: str) -> str:
    """Join wrapped continuation lines into their parent numbered reference entry.

    For numbered bibliographies (MDPI, Vancouver, IEEE …) the shared
    `_split_bibliography_entries` splitter can mistake an author name on a
    continuation line (e.g. "Bajracharya, R.; et al.") for the start of a new
    entry because it matches the author-name pattern.  Collapsing all lines
    between numbered starts onto a single line eliminates the ambiguity.

    Page headers (e.g. "Nutrients 2025, 17, 859  15 of 20") are stripped so
    they don't become spurious entries when they appear between page breaks
    inside the references section.

    Only called when numeric style is detected; author-year bibliographies use
    the splitter's own blank-line / author-pattern logic unchanged.
    """
    result: List[str] = []
    for line in bib_text.splitlines():
        stripped = line.rstrip()
        if not stripped:
            result.append("")
        elif _NUMERIC_ENTRY_START.match(stripped):
            result.append(stripped)
        elif _PAGE_HEADER_RE.search(stripped) and not _NUMERIC_ENTRY_START.match(stripped):
            # Skip running page headers ("Journal 2025, 17, 859  15 of 20")
            pass
        elif result and result[-1]:
            result[-1] += " " + stripped
        else:
            result.append(stripped)
    return "\n".join(result)


def _is_numeric_bibliography(bib_text: str) -> bool:
    matches = sum(
        1 for line in bib_text.splitlines()[:30]
        if _NUMERIC_ENTRY_START.match(line.strip())
    )
    return matches >= 2


def extract_bibliography_from_pdf(path: str) -> List[Dict]:
    """Parse bibliography entries from a PDF using DocumentIngestionTask's parsing methods.

    Uses the same splitting and parsing logic that runs during document ingestion
    so there is no duplicated extraction code.  Two pre-processing steps improve
    robustness for numbered-reference PDFs:

    1. Merge "N.\\n" (number on its own line) with the following line so the
       shared splitter sees the complete "N. Authors…" pattern.
    2. For numeric bibliographies, collapse multi-line entries onto single lines
       so continuation lines (e.g. "Bajracharya, R.; et al.") are not mistaken
       for the start of a new entry.
    """
    try:
        from core.services.document.document_ingestion_service import DocumentIngestionTask

        doc = fitz.open(path)
        try:
            pages_text = [doc.load_page(i).get_text() for i in range(len(doc))]
        finally:
            doc.close()
        raw_text = "\f".join(pages_text)

        # Step 1: merge standalone "N.\n" lines with the text that follows them.
        full_text = _STANDALONE_NUMBER_LINE.sub(r"\1. ", raw_text)

        task = DocumentIngestionTask(path=path, source_id=None, llm_manager=None, bus=None)
        spans = task._bibliography_spans(full_text)
        if not spans:
            return []
        bib_text = task._slice_spans(full_text, spans)

        # Step 2: for numbered lists, collapse wrapped lines so the shared
        # splitter does not split one entry on a continuation author name.
        if _is_numeric_bibliography(bib_text):
            bib_text = _collapse_numeric_continuations(bib_text)

        bibliography = task._extract_bibliography_entries(bib_text)

        result = []
        for entry in bibliography.values():
            journal = _journal_from_raw_bib(entry.raw)
            result.append({
                "citation_key": entry.key,
                "title": entry.title or "",
                "authors": ", ".join(entry.authors),
                "year": entry.year or "",
                "doi": entry.doi or "",
                "journal": journal,
            })
        return result
    except Exception:
        return []
