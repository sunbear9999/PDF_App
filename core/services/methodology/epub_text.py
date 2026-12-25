"""Complete EPUB text for the Methodology Library.

The project EPUB parser keeps headings and ``<p>`` only. Methods textbooks put definitions,
procedures and checklists in lists and tables, so this reader keeps those too, and records
where each block came from (spine position, file, chapter title). It is separate so project
extraction output, and everything cached from it, stays as it is.
"""
from __future__ import annotations

import posixpath
import re
from types import SimpleNamespace
from typing import Any, Iterator, List, Tuple

from core.models.extraction_models import DocumentBlock
from core.services.extraction.formats._markup_text import element_content
from core.services.extraction.formats._shared import make_provenance, normalize_text

VERSION = "1.0"
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_LEAVES = _HEADINGS | {"p", "dt", "figcaption", "caption", "pre", "summary"}
_CONTAINERS = {"body", "div", "section", "article", "main", "aside", "header", "footer", "ul", "ol", "dl", "li", "dd",
               "blockquote", "table", "thead", "tbody", "tfoot", "tr", "td", "th", "details", "figure", "form",
               "fieldset", "center"}
_SKIP = {"nav", "script", "style", "head", "template", "noscript"}
_TITLE_CLASS = re.compile(r"\b(?:chapter|part|front-matter|back-matter)-title\b")
_NUMBER_CLASS = re.compile(r"\b(?:chapter|part|front-matter|back-matter)-number\b")


class UnreadableEpub(ValueError):
    """The file is not an EPUB this app can read, or it is encrypted."""


def parse(path: str, doc_id: str) -> List[DocumentBlock]:
    documents = _documents(path)
    provenance = make_provenance("methodology_epub", VERSION, "methodology_epub")
    blocks: List[DocumentBlock] = []
    for spine_index, (href, soup) in enumerate(documents):
        body = soup.find("body") or soup
        chapter = _chapter_title(body)
        path_stack: List[Tuple[int, str]] = []
        for kind, node in _flow(body):
            text, _furniture, superscripts = element_content(node)
            if len(text) < 2 or (kind in _HEADINGS and text.strip().isdigit()):
                continue
            heading = int(kind[1]) if kind in _HEADINGS else None
            if heading is not None and text != chapter:
                path_stack = [item for item in path_stack if item[0] < heading] + [(heading, text)]
            blocks.append(DocumentBlock(
                block_id=f"{doc_id}_b{len(blocks)}", doc_id=doc_id, page_num=None,
                block_type="heading" if heading else {"li": "list", "tr": "table"}.get(kind, "paragraph"),
                exact_text=text, normalized_text=normalize_text(text), heading_level=heading,
                section_path=([chapter] if chapter else []) + [title for _level, title in path_stack],
                provenance=provenance, has_superscript=bool(superscripts),
                structure={"href": href, "spine": spine_index, "element": kind}))
    return blocks


def _documents(path: str) -> List[Tuple[str, Any]]:
    import warnings
    import zipfile
    import ebooklib
    from bs4 import BeautifulSoup
    from ebooklib import epub
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            encryption = archive.read("META-INF/encryption.xml") if "META-INF/encryption.xml" in names else b""
        # Obfuscated fonts also use encryption.xml; only encrypted text makes a book unreadable.
        if re.search(rb"URI=\"[^\"]+\.x?html?\"", encryption):
            raise UnreadableEpub("This EPUB is protected (DRM), so its text cannot be read.")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            book = epub.read_epub(path, options={"ignore_ncx": True})
    except UnreadableEpub:
        raise
    except Exception as exc:
        raise UnreadableEpub(f"This EPUB could not be opened; the file may be damaged ({exc}).") from exc
    found = []
    for item_id, _linear in book.spine:
        item = book.get_item_with_id(item_id)
        if item is None or item.get_type() != ebooklib.ITEM_DOCUMENT or isinstance(item, epub.EpubNav):
            continue
        found.append((posixpath.basename(item.get_name()), BeautifulSoup(item.get_content(), "html.parser")))
    return found


def _chapter_title(body: Any) -> str:
    title = body.find(attrs={"class": _TITLE_CLASS}) or body.find(["h1", "h2"])
    return element_content(title)[0] if title is not None else ""


def _flow(node: Any) -> Iterator[Tuple[str, Any]]:
    """Text units in reading order, each exactly once: leaves, table rows, and loose inline runs."""
    kind = getattr(node, "name", "") or ""
    inline: List[Any] = []

    def flush():
        if inline:
            yield (kind if kind in {"li", "dd", "blockquote"} else "p"), SimpleNamespace(children=list(inline))
            inline.clear()

    for child in getattr(node, "children", []):
        name = getattr(child, "name", None)
        if name in _SKIP or (name is None and type(child).__name__ in {"Comment", "Doctype", "ProcessingInstruction"}):
            continue
        if name is not None and _NUMBER_CLASS.search(" ".join(child.get("class") or [])):
            continue
        if name in _LEAVES:
            yield from flush()
            yield ("li" if name == "p" and kind == "li" else name), child
        elif name == "tr" and not child.find("table"):
            yield from flush()
            yield "tr", _row(child)
        elif name in _CONTAINERS or (name is not None and child.find(list(_LEAVES | {"li", "tr"}))):
            yield from flush()
            yield from _flow(child)
        else:
            inline.append(child)
    yield from flush()


def _row(row: Any) -> Any:
    children: List[Any] = []
    for cell in row.find_all(["td", "th"]):
        if children:
            children.append(" | ")
        children.append(cell)
    return SimpleNamespace(children=children)
