"""Read a model's suggested board changes and check every part before the user sees them.

The model writes three short sections (PLAN, CARDS, LINKS; one item per line, see the
"Board Changes System" prompt). ``parse`` returns a plain dict that can be saved with the chat:

    {plan, cards, edits, links, dropped, workspace_id}

Nothing here changes the board. Unknown types become Text, invalid links become a valid type or a plain
connection, quotes get the source's own wording or are marked as not found, and an edit may only touch
cards the model was shown in full.
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Dict, List, Mapping, Optional, Sequence

from core.models.ontology_model import EntityType as E
from core.models.ontology_model import RelationType as R
from core.services.knowledge import board_type_guide as types
from core.services.knowledge.board_card_text import QUOTE_TYPES, card_parts, clean, cut, type_name, words
from core.services.knowledge.board_prompts import EXAMPLE_TEXTS
from core.services.knowledge.quote_matching import match_quote

MOSTLY_COPIED = 0.7
MAX_CARDS, MAX_LINKS, MAX_PLAN = 24, 48, 8
SECTIONS = {"PLAN": "plan", "CARDS": "cards", "CARD": "cards", "EDITS": "cards", "LINKS": "links", "CONNECTIONS": "links"}
_HEADING = re.compile(r"^[#*\s]*([A-Za-z]+)[*:\s]*$")
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_ID = re.compile(r"^[\[(]?([abn]\d+)[\])]?$", re.I)         # a = new card, n = selected card, b = other card on the board
_NAME = re.compile(r"^[\[(]?([A-Za-z][\w\-]{0,40})[\])]?$")  # small models also name new cards themselves: s1_finding
_LABELLED = re.compile(r"^\[?(S\d+)\]?\s*[:.\-]?\s*(.*)$", re.S)
_QUOTED = re.compile(r"^[\"“](.{12,}?)[\"”](?:\s*\(.*\))?$", re.S)
_FIELD = re.compile(r"(?:^|;)\s*([A-Za-z][A-Za-z_ ]{1,24})=")
MIRRORED = {E.GAP.value: "description", E.ASSUMPTION.value: "condition_text", E.SECTION.value: "title"}
QUOTE_WORDS = {"quote", "quotation", "evidence"}
NOT_FOUND_NOTE = "These words were not found in your sources, so this is not a quote."


def _sections(raw: str) -> Dict[str, List[str]]:
    found: Dict[str, List[str]] = {"plan": [], "cards": [], "links": []}
    current = None
    for line in str(raw or "").replace("```", "").splitlines():
        heading = _HEADING.match(line.strip())
        if heading and heading.group(1).upper() in SECTIONS:
            current = SECTIONS[heading.group(1).upper()]
        elif line.strip() and current:
            found[current].append(_BULLET.sub("", line).strip())
    return found


def _cells(line: str) -> List[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _id(value: str) -> str:
    text = str(value or "").strip()
    match = _ID.match(text) or _NAME.match(text)
    return match.group(1).lower() if match else ""


def _pairs(text: str) -> Dict[str, str]:
    """``role=thesis; text=A longer text; with a semicolon`` -> dict; only ``name=`` starts a new value."""
    marks = list(_FIELD.finditer(text or ""))
    return {mark.group(1).strip().lower().replace(" ", "_"):
            text[mark.end():marks[i + 1].start() if i + 1 < len(marks) else len(text)].strip(" ;")
            for i, mark in enumerate(marks)}


class Reader:
    """One parse: what the model was shown (cards, passages) and what it wrote."""

    def __init__(self, registry, *, id_map: Mapping[str, str], editable: Sequence[str], text_locked: Sequence[str],
                 passages: List[Dict[str, Any]], model=None, workspace_id: int = 1):
        self.registry, self.id_map, self.passages = registry, dict(id_map or {}), list(passages or [])
        self.editable, self.text_locked = set(editable or []), set(text_locked or [])
        self.nodes = {node.id: node for node in getattr(model, "nodes", []) or []}
        self.edges = {(edge.source, edge.target, edge.relation_type) for edge in getattr(model, "edges", []) or []}
        self.by_text = {card_parts(node)[0].lower(): node.id for node in self.nodes.values() if card_parts(node)[0]}
        self.workspace_id = workspace_id
        self.cards: Dict[str, Dict[str, Any]] = {}      # model id -> card
        self.same: Dict[str, str] = {}                  # model id -> existing board card with the same text
        self.edits: List[Dict[str, Any]] = []
        self.dropped = 0

    def read(self, raw: str) -> Dict[str, Any]:
        parts = _sections(raw)
        for line in parts["cards"]:
            self._card_line(_cells(line))
        links = [link for link in map(self._link, map(_cells, parts["links"][:MAX_LINKS])) if link]
        plan = [cut(clean(line), 300) for line in parts["plan"] if clean(line)][:MAX_PLAN]
        return {"plan": plan, "cards": list(self.cards.values()), "edits": self.edits, "links": _unique(links),
                "dropped": self.dropped, "workspace_id": self.workspace_id}

    # -- cards -------------------------------------------------------------------
    def _card_line(self, cells: List[str]) -> None:
        cells = self._with_type(cells)
        short = _id(cells[0]) if cells else ""
        if not short or len(cells) < 3:
            self.dropped += 1
        elif short in self.id_map and self._means_board_card(short, cells):
            self._edit(short, cells[1:])
        elif short in self.cards or short in self.same or len(self.cards) >= MAX_CARDS:
            self.dropped += 1
        elif cells[1].strip().lower() in QUOTE_WORDS:
            self._quote(short, cells[2:])
        else:
            self._card(short, cells[1], cells[2:])

    def _with_type(self, cells: List[str]) -> List[str]:
        """``s1_finding | the text | finding``: put the type back in its column, from the end or from the name."""
        if len(cells) < 2 or len(cells[1].split()) < 4 or _FIELD.match(cells[1]) or types.entity_key(self.registry, cells[1])[0]:
            return cells
        named = [*cells[2:], *reversed(re.split(r"[_\-]", cells[0]))]
        found = next((name for name in named if types.entity_key(self.registry, name)[0]), E.TEXT.value)
        return [cells[0], found, cells[1], *(cell for cell in cells[2:] if cell != found)]

    def _means_board_card(self, short: str, cells: List[str]) -> bool:
        """False when the model numbered a new card like one on the board (another type, no word in common)."""
        if _id_word(cells[1]):
            return True
        node = self.nodes.get(self.id_map[short])
        if cells[1].strip().lower() in QUOTE_WORDS and "note=" not in cells[2].lower():
            wanted = words(" ".join(cells[2:4]))        # a quote's words never change, so other words are a new quote
            return node is not None and len(wanted & words(card_parts(node)[0])) * 2 > len(wanted)
        same_type = node is not None and types.entity_key(self.registry, cells[1])[0] == node.entity_type
        return node is not None and (same_type or bool(words(" ".join(cells[2:])) & words(card_parts(node)[0])))

    def _add(self, short: str, card: Dict[str, Any]) -> None:
        if card["text"].lower() in EXAMPLE_TEXTS:
            self.dropped += 1                       # copied from the prompt's example
            return
        existing = self.by_text.get(card["text"].lower())
        if existing:
            self.same[short] = existing             # already on the board: links use the existing card
            return
        self.cards[short] = {"id": f"ai:{uuid.uuid4()}", "note": "", "fields": {}, "source": {}, "check": "", **card}

    def _card(self, short: str, written: str, cells: List[str]) -> None:
        key, preset = types.entity_key(self.registry, written)
        key = key or E.TEXT.value
        blueprint = self.registry.get_entity_blueprint(key)
        text, label, more = clean(cells[0]), "", []
        fields: Dict[str, Any] = dict(preset)
        for part in "; ".join(cells[1:]).split(";"):
            part = clean(part)
            name, _, value = part.partition("=")
            found = types.field_value(blueprint, name, value) if value else (None, None)
            if found[0]:
                fields[found[0]] = found[1]
            elif re.fullmatch(r"\[?S\d+\]?", part):
                label = part
            elif part and not value and part.lower() not in text.lower():
                more.append(part)
        if _FIELD.match(text) and _pairs(text).get("text"):
            text = _pairs(text)["text"]
        if not text:
            self.dropped += 1
            return
        copied = match_quote(text, label, self.passages) if key in {E.FINDING.value, E.TEXT.value, E.CLAIM.value} else None
        if copied and len(copied["text"]) >= len(text) * MOSTLY_COPIED:
            self._add_quote(short, copied, " ".join(more))   # source wording is a quote, whatever it was called
            return
        mirrored = MIRRORED.get(key)
        if mirrored and not fields.get(mirrored):
            fields[mirrored] = text
        self._add(short, {"type": key, "text": clean(f"{text} {' '.join(more)}"), "fields": fields})

    def _add_quote(self, short: str, found: Dict[str, Any], note: str) -> None:
        block = found["passage"]
        self._add(short, {
            "type": E.QUOTE.value, "text": found["text"],
            "note": "" if types.entity_key(self.registry, clean(note))[0] else clean(note),     # "finding" is no note
            "corrected": found["corrected"],
            "source": {key: block.get(key) for key in ("artifact_id", "artifact_type", "source_id", "source_type",
                                                       "doc_name", "page", "source_locator")}})

    def _quote(self, short: str, cells: List[str]) -> None:
        first = _LABELLED.match(cells[0])
        label, rest = (first.group(1), [first.group(2), *cells[1:]]) if first else ("", list(cells))
        rest = [cell for cell in rest if cell] or [""]
        wording, tail = rest[0], "; ".join(rest[1:])
        inside = _QUOTED.match(wording)
        wording, note = inside.group(1) if inside else wording, _pairs(tail).get("note", tail)
        found = match_quote(wording, label, self.passages)
        if found is None:
            text = clean(wording).strip("\"“” ")
            if text:
                self._add(short, {"type": E.TEXT.value, "text": text, "note": clean(note), "check": NOT_FOUND_NOTE})
            return
        self._add_quote(short, found, note)

    # -- edits -------------------------------------------------------------------
    def _edit(self, short: str, cells: List[str]) -> None:
        node = self.nodes.get(self.id_map[short])
        if short not in self.editable or node is None:
            self.dropped += 1
            return
        written = _pairs("; ".join(cells[1:]))
        if "text" not in written and not _FIELD.match(cells[1]):    # "n1 | edit | the improved text | field=value"
            written["text"] = cells[1]
        blueprint = self.registry.get_entity_blueprint(node.entity_type)
        text, note = card_parts(node)
        is_quote = (node.entity_type or "") in QUOTE_TYPES
        before, after = {}, {}
        for name, value in written.items():
            value = clean(value)
            if name == "text" and not is_quote and short not in self.text_locked and value and value != text:
                before["text"], after["text"] = text, value
            elif name == "note" and is_quote and value and value != note:
                before["note"], after["note"] = note, value
            elif name not in {"text", "note"}:
                key, checked = types.field_value(blueprint, name, value)
                old = (node.entity_properties or {}).get(key) if key else None
                if key and checked != old:
                    before[key], after[key] = old, checked
        if after:
            self.edits.append({"node_id": node.id, "title": cut(text, 80), "type": node.entity_type,
                               "before": before, "after": after})
        else:
            self.dropped += 1

    # -- links -------------------------------------------------------------------
    def _end(self, value: str) -> Optional[Dict[str, str]]:
        short = _id(value)
        if short in self.cards:
            return {"id": self.cards[short]["id"], "type": self.cards[short]["type"], "title": cut(self.cards[short]["text"], 60)}
        node = self.nodes.get(self.same.get(short) or self.id_map.get(short) or "")
        return {"id": node.id, "type": node.entity_type, "title": cut(card_parts(node)[0], 60)} if node else None

    def _link(self, cells: List[str]) -> Optional[Dict[str, Any]]:
        if len(cells) < 3:                              # "a1 supports a2"
            loose = re.match(r"^\W*([abn]\d+)\W+([A-Za-z_/ ]+?)\W+([abn]\d+)\b(.*)$", " ".join(cells), re.I)
            cells = list(loose.groups()) if loose else cells
        ends = [index for index, cell in enumerate(cells[:3]) if self._end(cell)]
        if len(ends) != 2:
            self.dropped += 1
            return None
        name = cells[next(index for index in range(3) if index not in ends)]
        source, target = (self._end(cells[index]) for index in ends)
        if not source or not target or source["id"] == target["id"]:
            self.dropped += 1
            return None
        key, turned = types.relation_key(self.registry, name)
        if turned:
            source, target = target, source
        relation, swap = types.valid_relation(self.registry, key or R.BASIC.value, source["type"], target["type"])
        if swap:
            source, target = target, source
        if (source["id"], target["id"], relation) in self.edges:
            return None                                 # already on the board
        label = clean(name).replace("_", " ").lower() if relation == R.BASIC.value else type_name(relation).replace("_", " ")
        return {"id": f"ai:{uuid.uuid4()}", "source": source["id"], "target": target["id"], "type": relation,
                "label": cut(label, 60), "note": cut(clean(" ".join(cells[3:])).strip(" |-:"), 240),
                "source_title": source["title"], "target_title": target["title"]}


def _id_word(cell: str) -> bool:
    return cell.strip().lower() in {"edit", "update", "change"}


def _unique(links: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen, out = set(), []
    for link in links:
        key = (link["source"], link["target"], link["type"])
        if key not in seen:
            seen.add(key)
            out.append(link)
    return out


def is_empty(proposal: Mapping[str, Any]) -> bool:
    return not (proposal.get("cards") or proposal.get("edits") or proposal.get("links"))
