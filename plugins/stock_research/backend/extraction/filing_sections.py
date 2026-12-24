"""Visible, item-aligned filing excerpts with reproducible source coordinates."""
from bisect import bisect_right
from dataclasses import dataclass, replace
import re

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

ITEM = re.compile(r"^item\s+(\d{1,2}(?:\.\d{2}|[a-z])?)(?:\s*[.\u2013\u2014:\-]\s*|\s+|$)(.*)", re.I)
PART = re.compile(r"^part\s+(i{1,3}|iv)\b", re.I)
NOTE = re.compile(r"^note\s+(\d{1,3}[a-z]?)(?:\s*[.\u2013\u2014:\-]\s*|\s+|$)(.*)", re.I)
PROXY = {
    "executive compensation": "COMPENSATION", "compensation discussion and analysis": "COMPENSATION",
    "summary compensation table": "COMPENSATION.TABLE",
    "security ownership": "OWNERSHIP", "beneficial ownership": "OWNERSHIP",
    "corporate governance": "GOVERNANCE", "board of directors": "GOVERNANCE.BOARD",
    "audit committee report": "GOVERNANCE.AUDIT",
}
ITEMS = {
    "10-K": frozenset(("1", "1A", "1B", "1C", "2", "3", "4", "5", "6", "7", "7A", "8", "9",
                       "9A", "9B", "9C", "10", "11", "12", "13", "14", "15", "16")),
    "10-Q": frozenset(("1", "1A", "2", "3", "4", "5", "6")),
}
HINTS = {
    ("10-Q", "financial statements"): "I", ("10-Q", "management"): "I",
    ("10-Q", "market risk"): "I", ("10-Q", "controls"): "I",
    ("10-Q", "legal proceedings"): "II", ("10-Q", "risk factors"): "II",
    ("10-Q", "unregistered sales"): "II", ("10-Q", "defaults"): "II",
    ("10-Q", "mine safety"): "II", ("10-Q", "other information"): "II", ("10-Q", "exhibits"): "II",
}
GROUPS = {
    "10-K": {"1A": "risk_factors", "7": "mda", "8": "financials", "9A": "controls"},
    "10-Q": {"II.1A": "risk_factors", "I.2": "mda", "I.1": "financials", "I.4": "controls"},
}
BLOCKS = {"p", "div", "li", "td", "th", "pre", "blockquote", *(f"h{i}" for i in range(1, 7))}
HIDDEN = {"script", "style", "noscript", "template", "ix:header", "ix:hidden", "ix:resources"}
MAX_HEADING = 220
GROUPED_ITEM = re.compile(r"^[1-9]\.\d{2}$")


@dataclass(frozen=True)
class TextBlock:
    text: str
    raw_start: int
    line: int
    start: int = 0
    end: int = 0
    styled: bool = False
    toc: bool = False
    page: int | None = None
    block_id: str = ""


@dataclass(frozen=True)
class Section:
    code: str
    title: str
    kind: str
    start: int
    end: int
    line_start: int
    line_end: int
    raw_start: int
    raw_end: int
    parent: str = ""


def clean(text):
    return " ".join(str(text).replace("\u200b", "").split())


def _tag_offset(tag, lines):
    return lines[(tag.sourceline or 1) - 1] + (tag.sourcepos or 0)


def _discard_hidden(soup):
    for tag in soup.find_all(True):
        if not tag.name:
            continue
        style = (tag.get("style") or "").replace(" ", "").casefold()
        if (tag.name in HIDDEN or tag.has_attr("hidden") or tag.get("aria-hidden") == "true"
                or "display:none" in style or "visibility:hidden" in style):
            tag.decompose()


def _block(node, lines):
    fragments = [part for part in node if not isinstance(part, Comment)]
    text = clean("".join(str(part) if isinstance(part, NavigableString) else part.get_text()
                         for part in fragments if getattr(part, "name", None) not in BLOCKS))
    if not text:
        return None
    local_links = [a for a in node.find_all("a", href=True) if a["href"].startswith("#")]
    linked = sum(len(clean(a.get_text())) for a in local_links)
    styled = (node.name.startswith("h") or node.name in {"b", "strong"}
              or bool(node.find(["b", "strong"])) or "font-weight" in str(node.get("style", "")))
    return TextBlock(text, _tag_offset(node, lines), node.sourceline or 1,
                     styled=styled, toc=bool(linked and linked * 2 >= len(text)))


def html_blocks(raw):
    soup = BeautifulSoup(raw, "html.parser")
    _discard_hidden(soup)
    lines = [0, *(m.end() for m in re.finditer("\n", raw))]
    root = soup.body or soup
    blocks = []
    for node in root.find_all(BLOCKS):
        if node.find(BLOCKS):
            continue
        block = _block(node, lines)
        if block:
            blocks.append(block)
    if not blocks:
        text = clean(root.get_text(" ", strip=True))
        if text:
            blocks.append(TextBlock(text, 0, 1))
    return soup, position_blocks(blocks), lines


def position_blocks(blocks):
    positioned, offset = [], 0
    for block in blocks:
        positioned.append(replace(block, start=offset, end=offset + len(block.text)))
        offset += len(block.text) + 1
    return positioned


def plain_blocks(raw):
    blocks, offset = [], 0
    for line, value in enumerate(raw.splitlines(keepends=True), 1):
        if text := clean(value):
            blocks.append(TextBlock(text, offset, line))
        offset += len(value)
    return position_blocks(blocks)


def _part_for(form, title, part):
    if form != "10-Q" or part:
        return part
    title = title.casefold()
    return next((v for (f, cue), v in HINTS.items() if f == form and title.startswith(cue)), "")


def _header(block, form, part):
    text = block.text
    if len(text) > MAX_HEADING or block.toc or re.search(r"\.{3,}\s*\d+$", text):
        return None
    if match := ITEM.match(text):
        number, title = match[1].upper(), match[2]
        if form == "8-K" and GROUPED_ITEM.fullmatch(number):
            return number, "item"
        if number in ITEMS.get(form, ()):
            prefix = _part_for(form, title, part)
            return f"{prefix}.{number}" if form == "10-Q" and prefix else number, "item"
        if not form and (block.styled or GROUPED_ITEM.fullmatch(number)):
            return number, "item"
    if form == "DEF 14A":
        folded = text.casefold().rstrip(".:")
        for title, code in PROXY.items():
            if folded == title or (block.styled and folded.startswith(title + " ")):
                return code, "proxy"
    return None


def _choose_boundaries(blocks, form):
    by_code, part = {}, ""
    for i, block in enumerate(blocks):
        if not block.toc and (match := PART.match(block.text)):
            part = match[1].upper()
        header = _header(block, form, part)
        if not header:
            continue
        code, kind = header
        following = blocks[i + 1:i + 4]
        prose = sum(len(b.text) for b in following if not b.toc and not ITEM.match(b.text))
        score = (prose >= 80, block.styled, prose, i)
        if code not in by_code or score > by_code[code][0]:
            by_code[code] = (score, i, kind)
    return sorted((i, code, kind) for code, (_, i, kind) in by_code.items())


def _note_boundaries(blocks, items):
    parent, at, notes = "", 0, {}
    for i, block in enumerate(blocks):
        if at < len(items) and items[at][0] == i:
            parent = items[at][1]
            at += 1
        match = NOTE.match(block.text)
        if (not match or block.toc or not match[2] or len(block.text) > MAX_HEADING
                or (not block.styled and re.search(r"[.!?]\s", match[2]))):
            continue
        if not block.styled and not re.match(r"^note\s+\w+\s*[.\u2013\u2014:\-]", block.text, re.I):
            continue
        key = f"NOTE.{match[1].upper()}"
        # A standalone heading in the financial section outranks a passing reference.
        score = (parent in {"8", "I.1"}, block.styled, i)
        if key not in notes or score > notes[key][0]:
            notes[key] = (score, i, parent)
    return sorted((i, key, parent) for key, (_, i, parent) in notes.items())


def sections_for(blocks, form, raw_length=None):
    if not blocks:
        return []
    form = form.upper().removesuffix("/A")
    raw_end = raw_length if raw_length is not None else blocks[-1].raw_start + len(blocks[-1].text)
    items = _choose_boundaries(blocks, form)
    if not items or items[0][0]:
        items.insert(0, (0, "COVER" if items else "DOCUMENT", "document"))
    notes = _note_boundaries(blocks, items)
    item_ends = sorted({len(blocks), *(i for i, _, _ in items)})
    note_ends = sorted({*item_ends, *(i for i, _, _ in notes)})
    result = []
    for i, code, kind in items:
        result.append(_section(blocks, i, item_ends[bisect_right(item_ends, i)], code,
                               GROUPS.get(form, {}).get(code, kind), raw_end))
    for i, code, parent in notes:
        result.append(_section(blocks, i, note_ends[bisect_right(note_ends, i)], code, "note", raw_end, parent))
    return sorted(result, key=lambda section: (section.start, section.parent != ""))


def _section(blocks, begin, end, code, kind, raw_end, parent=""):
    first, last = blocks[begin], blocks[end - 1]
    return Section(code, first.text, kind, first.start, last.end, first.line, last.line,
                   first.raw_start, blocks[end].raw_start if end < len(blocks) else raw_end, parent)


def containing_section(sections, offset, *, raw=False):
    key = (lambda s: (s.raw_start, s.raw_end)) if raw else (lambda s: (s.start, s.end))
    matches = [s for s in sections if key(s)[0] <= offset < key(s)[1]]
    return min(matches, key=lambda s: (s.kind != "note", key(s)[1] - key(s)[0]), default=None)
