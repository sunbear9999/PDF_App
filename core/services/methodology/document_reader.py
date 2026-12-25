"""Turn a library document into located blocks, with a clear reason when it cannot be read."""
from __future__ import annotations

import os
import re
import unicodedata
from typing import Any, Callable, Dict, List, Tuple

from core.models.extraction_models import DocumentBlock
from core.services.methodology import epub_text

SCANNED_CHARS_PER_PAGE = 40          # fewer extractable characters than this on average: pages are images
TEXT_TYPES = ("epub", "pdf", "docx", "html", "md", "txt", "rtf", "doc")


class DocumentProblem(ValueError):
    """The document cannot be indexed. ``status`` is stored with it; the message is for the user."""

    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


class DocumentReader:
    """Reuses the app's parsers. EPUB alone has a fuller reader (lists and tables, see ``epub_text``)."""

    def __init__(self, format_registry: Any, parser_registry: Any, section_extractor: Any) -> None:
        self.formats, self.parsers, self.sections = format_registry, parser_registry, section_extractor

    def supported_extensions(self) -> List[str]:
        return [ext for spec in self.formats.all() if spec.source_type in TEXT_TYPES and self._available(spec.source_type)
                for ext in spec.extensions]

    def _available(self, source_type: str) -> bool:
        try:
            return bool(self.formats.is_available(source_type))
        except Exception:
            return False

    def source_type(self, path: str) -> str:
        extension = os.path.splitext(path)[1].lower()
        found = next((spec.source_type for spec in self.formats.all()
                      if spec.source_type in TEXT_TYPES and extension in spec.extensions), "")
        if not found or not self._available(found):
            raise DocumentProblem("unsupported", f"“{extension or os.path.basename(path)}” files cannot be added to the "
                                                 "Methodology Library. Use PDF, EPUB, DOCX, HTML, Markdown or text.")
        return found

    def read(self, path: str, source_type: str, doc_id: str,
             cancelled: Callable[[], bool] = lambda: False) -> List[DocumentBlock]:
        if not os.path.isfile(path):
            raise DocumentProblem("missing", "The library's copy of this document is missing. Replace or remove it.")
        if source_type == "epub":
            blocks = self._epub(path, doc_id)
        elif source_type == "pdf":
            blocks = self._pdf(path, doc_id)
        else:
            blocks = self._sectioned(self._parse(source_type, path, doc_id))
        if cancelled():
            return []
        if not any(block.exact_text.strip() for block in blocks):
            raise DocumentProblem("empty", "No readable text was found in this document.")
        return blocks

    @staticmethod
    def _epub(path: str, doc_id: str) -> List[DocumentBlock]:
        try:
            return epub_text.parse(path, doc_id)
        except epub_text.UnreadableEpub as exc:
            raise DocumentProblem("protected" if "DRM" in str(exc) else "corrupt", str(exc)) from exc

    def _parse(self, source_type: str, path: str, doc_id: str) -> List[DocumentBlock]:
        spec = self.formats.get(source_type)
        try:
            return list(self.parsers.get_parser(spec.parser_provider_id)(path, doc_id) or [])
        except Exception as exc:
            print(f"[MethodologyLibrary] Could not read {source_type}: {exc}")
            raise DocumentProblem("corrupt", "This document could not be read; it may be damaged.") from exc

    def _pdf(self, path: str, doc_id: str) -> List[DocumentBlock]:
        labels = pdf_page_labels(path)
        blocks = self._parse("pdf", path, doc_id)
        if sum(len(b.exact_text.strip()) for b in blocks) < SCANNED_CHARS_PER_PAGE * max(1, len(labels)):
            raise DocumentProblem("needs_ocr", "This PDF is scanned: its pages are images without text. "
                                               "Run text recognition (OCR) to make it searchable.")
        for block in blocks:
            if block.page_num is not None and block.page_num < len(labels) and labels[block.page_num]:
                block.structure = {**(block.structure or {}), "printed_page": labels[block.page_num]}
        return self._sectioned(blocks)

    def _sectioned(self, blocks: List[DocumentBlock]) -> List[DocumentBlock]:
        try:
            _sections, updated = self.sections.extract(blocks)
            return updated
        except Exception as exc:                     # structure is an aid: text without headings is still usable
            print(f"[MethodologyLibrary] Section structure unavailable: {exc}")
            return blocks


def pdf_page_labels(path: str) -> List[str]:
    """The printed page label of every page ("" when the file defines none). Raises for unreadable files."""
    import fitz
    try:
        with fitz.open(path) as document:
            if document.needs_pass:
                raise DocumentProblem("protected", "This PDF is password-protected. Remove the password in a PDF "
                                                   "application, then import the unlocked copy.")
            if document.page_count == 0:
                raise DocumentProblem("empty", "This PDF has no pages.")
            return [page.get_label() or "" for page in document]
    except DocumentProblem:
        raise
    except Exception as exc:
        raise DocumentProblem("corrupt", "This PDF could not be opened; it may be damaged.") from exc


def describe(path: str, source_type: str) -> Dict[str, Any]:
    """Title, authors, publisher and stated rights from the file itself. Never raises."""
    try:
        found = _epub_metadata(path) if source_type == "epub" else _pdf_metadata(path) if source_type == "pdf" else {}
    except Exception:
        found = {}
    found = {key: value for key, value in found.items() if value}
    found.setdefault("title", re.sub(r"[_\s]+", " ", os.path.splitext(os.path.basename(path))[0]).strip() or "Untitled")
    return found


def _epub_metadata(path: str) -> Dict[str, Any]:
    import posixpath
    import zipfile
    from bs4 import BeautifulSoup
    with zipfile.ZipFile(path) as archive:
        opf = BeautifulSoup(archive.read("META-INF/container.xml"), "lxml-xml").find("rootfile")["full-path"]
        info = archive.getinfo(posixpath.normpath(opf))
        if info.file_size > 8 * 1024 * 1024:
            return {}
        package = BeautifulSoup(archive.read(info), "lxml-xml").find("metadata")

    def values(name: str) -> List[str]:
        return [_clean(tag.get_text()) for tag in package.find_all(name) if _clean(tag.get_text())]
    first = lambda name: next(iter(values(name)), "")
    return {"title": first("title"), "authors": values("creator"), "publisher": first("publisher"),
            "published": first("date")[:10], "stated_rights": first("rights")[:500]}


def _pdf_metadata(path: str) -> Dict[str, Any]:
    import fitz
    with fitz.open(path) as document:
        info = document.metadata or {}
    authors = [_clean(part) for part in re.split(r";| and |&", info.get("author") or "") if _clean(part)]
    date = re.match(r"D:(\d{4})", info.get("creationDate") or "")
    return {"title": _clean(info.get("title") or ""), "authors": authors, "published": date.group(1) if date else ""}


def _clean(value: str) -> str:
    return " ".join("".join(c for c in str(value) if unicodedata.category(c)[0] != "C" or c.isspace()).split())


def block_record(block: DocumentBlock) -> Dict[str, Any]:
    """What the library keeps of a block: enough to show it in the reader and highlight inside it."""
    structure = {k: v for k, v in (block.structure or {}).items() if k in {"href", "spine", "element", "printed_page"}}
    return {"block_id": block.block_id, "type": block.block_type, "text": block.exact_text, "page": block.page_num,
            "level": block.heading_level, "section": list(block.section_path or []),
            "bbox": [round(float(v), 2) for v in block.bbox] if block.bbox else None,
            "font_size": block.font_size, "bold": block.is_bold, "structure": structure}


def block_from_record(record: Dict[str, Any], doc_id: str) -> DocumentBlock:
    from core.services.extraction.formats._shared import normalize_text
    return DocumentBlock(
        block_id=record["block_id"], doc_id=doc_id, page_num=record.get("page"), block_type=record["type"],
        exact_text=record["text"], normalized_text=normalize_text(record["text"]), bbox=record.get("bbox"),
        font_size=record.get("font_size"), is_bold=record.get("bold"), heading_level=record.get("level"),
        section_path=list(record.get("section") or []), structure=dict(record.get("structure") or {}))


def read_and_locate(reader: DocumentReader, path: str, source_type: str, doc_id: str,
                    cancelled: Callable[[], bool]) -> Tuple[List[Dict[str, Any]], int]:
    records = [block_record(b) for b in reader.read(path, source_type, doc_id, cancelled) if b.exact_text]
    return records, sum(len(r["text"]) for r in records)
