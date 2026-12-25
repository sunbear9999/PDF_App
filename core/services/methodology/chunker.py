"""Split a document into passages that follow its own structure.

A passage stays inside one section, keeps a list with the sentence that introduces it, and
is made only of exact slices of the document's blocks: ``text`` is what the source says,
character for character, and ``spans`` say where each slice sits so the reader can highlight
it. ``search_text`` is separate and may be changed freely.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, Iterator, List

CHUNK_VERSION = "1"
TARGET_CHARS = 1100
MAX_CHARS = 1700
MIN_CHARS = 260
SEPARATOR = "\n"
_FURNITURE = {"header", "footer", "page_number", "watermark", "boilerplate"}
_SENTENCE_END = re.compile(r"(?<=[.!?])[\"'”’)\]]*\s+(?=[\"'“‘(\[]?[A-Z0-9])")
_NOT_CONTENT = re.compile(r"interactive (?:H5P )?element has been excluded|elements? has been excluded from this version", re.I)
# Parts of a book that hold no guidance: found by searching the library, never sent to the assistant.
_BACK_MATTER = re.compile(
    r"^[\W\d]*(?:(?:chapter |end ?)?(?:references|bibliography|works cited|notes)|further readings?|"
    r"additional (?:resources|readings?)|resources for further reading|"
    r"(?:image|media|photo|figure) (?:attributions?|credits)|credits|about the (?:authors?|editors?|contributors?)|"
    r"accessibility(?: assessment| statement)?|review statement|version history|acknowledge?ments|dedication|"
    r"copyright(?: page| notice)?|creative commons licen[sc]e|licen[sc]e|recommended citation|(?:subject )?index|"
    r"(?:table of )?contents|cover|title page|a note to instructors.*)(?:\s*\([^)]*\))?\W*$", re.I)


def is_back_matter(section: List[str], block_type: str = "") -> bool:
    return block_type == "bibliography" or any(_BACK_MATTER.match(title or "") for title in section)


def passages(blocks: List[Dict[str, Any]], version_id: str) -> Iterator[Dict[str, Any]]:
    index = 0
    for group in _groups(blocks):
        for spans in _pack(group):
            yield _passage(spans, version_id, index)
            index += 1


def _groups(blocks: List[Dict[str, Any]]) -> Iterator[List[Dict[str, Any]]]:
    """Consecutive content blocks of one section. A very short section joins the next one in its chapter."""
    group: List[Dict[str, Any]] = []
    for block in blocks:
        if block["type"] in _FURNITURE or _NOT_CONTENT.search(block["text"]) or not block["text"].strip():
            continue
        if group and _section_changed(group, block):
            yield group
            group = []
        group.append(block)
    if group:
        yield group


def _section_changed(group: List[Dict[str, Any]], block: Dict[str, Any]) -> bool:
    last = group[-1]
    if last["section"] == block["section"]:
        return False
    if last["section"][:1] != block["section"][:1] or _back(last) != _back(block):
        return True
    return sum(len(b["text"]) for b in group) >= MIN_CHARS


def _back(block: Dict[str, Any]) -> bool:
    return is_back_matter(block["section"], block["type"])


def _pack(group: List[Dict[str, Any]]) -> Iterator[List[Dict[str, Any]]]:
    """Fill passages up to the target; break early rather than strand a heading or a list's lead-in."""
    current: List[Dict[str, Any]] = []
    size = 0
    pieces = [piece for block in group for piece in _pieces(block)]
    remaining = sum(p["end"] - p["start"] for p in pieces)
    for piece in pieces:
        length = piece["end"] - piece["start"]
        full = size + length > MAX_CHARS or (size >= TARGET_CHARS and remaining >= MIN_CHARS)
        if current and full:
            carried = _trailing_lead(current)
            current = current[:len(current) - len(carried)]
            if current:
                yield current
            current, size = carried, sum(p["end"] - p["start"] for p in carried)
        current.append(piece)
        size += length
        remaining -= length
    if current:
        yield current


def _trailing_lead(current: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    keep = len(current)
    while keep > 1:
        block = current[keep - 1]["block"]
        text = block["text"].rstrip()
        if block["type"] != "heading" and not (text.endswith(":") and len(text) < 400):
            break
        keep -= 1
    return current[keep:] if keep < len(current) and len(current) - keep <= 3 else []


def _pieces(block: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The whole block, or sentence-bounded slices of a very long one."""
    text = block["text"]
    if len(text) <= MAX_CHARS:
        return [{"block": block, "start": 0, "end": len(text)}]
    cuts = [m.end() for m in _SENTENCE_END.finditer(text)] + [len(text)]
    found, start, last = [], 0, 0
    for cut in cuts:
        while cut - start > MAX_CHARS:
            end = last if last > start else _word_break(text, start + MAX_CHARS)
            found.append({"block": block, "start": start, "end": end})
            start = end
        last = cut
        if cut - start >= TARGET_CHARS and len(text) - cut >= MIN_CHARS:
            found.append({"block": block, "start": start, "end": cut})
            start = cut
    if start < len(text):
        found.append({"block": block, "start": start, "end": len(text)})
    return found


def _word_break(text: str, limit: int) -> int:
    space = text.rfind(" ", limit - 200, limit)
    return space + 1 if space > 0 else limit


def _passage(pieces: List[Dict[str, Any]], version_id: str, index: int) -> Dict[str, Any]:
    spans, texts = [], []
    for piece in pieces:
        block, start, end = piece["block"], piece["start"], piece["end"]
        quote = block["text"][start:end]
        spans.append({"block_id": block["block_id"], "char_start": start, "char_end": end, "page": block["page"],
                      "bbox": block["bbox"]})
        texts.append(quote)
    text = SEPARATOR.join(texts)
    weight: Dict[tuple, int] = {}
    for piece in pieces:
        key = tuple(piece["block"]["section"])
        weight[key] = weight.get(key, 0) + piece["end"] - piece["start"]
    section = list(max(weight, key=weight.get))
    first = pieces[0]["block"]
    pages = [p["block"]["page"] for p in pieces if p["block"]["page"] is not None]
    structure = first.get("structure") or {}
    location = {"page": min(pages) if pages else None, "page_end": max(pages) if pages else None,
                "printed_page": structure.get("printed_page", ""),
                "printed_end": (pieces[-1]["block"].get("structure") or {}).get("printed_page", ""),
                "href": structure.get("href", ""), "spine": structure.get("spine"), "block_id": first["block_id"], "chunk_version": CHUNK_VERSION}
    digest = hashlib.sha256(f"{version_id}\x1f{index}\x1f{text}".encode("utf-8")).hexdigest()[:20]
    back = all(is_back_matter(p["block"]["section"], p["block"]["type"]) for p in pieces) or not _readable(text)
    return {"id": f"mp:{digest}", "text": text, "section": section, "location": location, "spans": spans,
            "role": "back" if back else "body", "search_text": " › ".join(section) + "\n" + " ".join(text.split())}


def _readable(text: str) -> bool:
    """A lone heading or a line of symbols is not guidance."""
    return len(re.findall(r"[^\W\d_]{2,}", text)) >= 8
