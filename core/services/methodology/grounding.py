"""Assemble the second request: whole passages, clearly labelled, inside the model's context.

Only passages that end up in the request are "supplied"; ids are given out after packing, so
an answer can never validly cite something the model did not see.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List

from core.services.methodology import citations
from core.utils.context_budget import estimate_tokens

METHOD_SHARE = 0.6            # of the room, when project evidence is used too
OVERHEAD_TOKENS = 256         # same allowance as the final check in fit_text_request
MARGIN_TOKENS = 64
MAX_HISTORY_SHARE = 0.25
MAX_MANIFEST_SHARE = 0.2
MAX_GUIDANCE_CHARS = 1500
NONE_FOUND = "(none)"


@dataclass
class Grounding:
    request: str = ""
    methodology: List[Dict[str, Any]] = field(default_factory=list)     # supplied cards, M1…
    project: List[Dict[str, Any]] = field(default_factory=list)         # supplied cards, P1…
    left_out: int = 0

    @property
    def texts(self) -> Dict[str, str]:
        return {card["label"]: card["text"] for card in [*self.methodology, *self.project]}


def assemble(template: str, fields: Dict[str, str], passages: List[Dict[str, Any]], evidence: List[Dict[str, Any]],
             room_tokens: int) -> Grounding:
    """Fill ``template`` once. ``fields`` are plain values; document text is never re-read as a template."""
    fields = dict(fields)
    for name, share in (("history", MAX_HISTORY_SHARE), ("manifest", MAX_MANIFEST_SHARE)):
        fields[name] = _tail(fields.get(name, ""), int(room_tokens * share)) if name == "history" else \
            _head(fields.get(name, ""), int(room_tokens * share))
    fixed = _fill(template, {**fields, "methodology": NONE_FOUND, "evidence": NONE_FOUND})
    room = room_tokens - estimate_tokens(fixed) - OVERHEAD_TOKENS - MARGIN_TOKENS
    first = int(room * METHOD_SHARE) if evidence else room
    chosen, used = _take(passages, first)
    kept, used_evidence = _take(evidence, room - used)
    more, _ = _take([p for p in passages if p not in chosen], room - used - used_evidence)
    chosen = [p for p in passages if p in chosen or p in more]
    result = Grounding(left_out=len(passages) - len(chosen))
    result.methodology = [citations.methodology_card(f"M{i}", p) for i, p in enumerate(chosen, 1)]
    result.project = [citations.project_card(f"P{i}", b) for i, b in enumerate(kept, 1)]
    result.request = _fill(template, {**fields, "methodology": render(result.methodology) or NONE_FOUND,
                                      "evidence": render(result.project) or NONE_FOUND})
    return result


def render(cards: List[Dict[str, Any]]) -> str:
    return "\n\n".join(_block(card["label"], card["title"], card["section"], card["page"], card["text"]) for card in cards)


def _block(label: str, title: str, section: List[str], page: str, text: str) -> str:
    where = " · ".join(part for part in (title, " > ".join(section[-2:]), page) if part)
    return f"[{label}] {where}\n<passage>\n{_inert(text)}\n</passage>"


def _inert(text: str) -> str:
    """Document text cannot close its own frame or pose as another passage. The stored text is unchanged."""
    text = re.sub(r"</?\s*passage\s*>", "", text, flags=re.I)
    return re.sub(r"\[([MP]\d{1,3})\]", r"(\1)", text)


def _take(items: List[Dict[str, Any]], room: int):
    taken, used = [], 0
    for item in items:
        source = item.get("source")
        title = source["title"] if isinstance(source, dict) else item.get("doc_name", "")
        cost = estimate_tokens(_block("M99", title, list(item.get("section") or []), "page 0000 of the file (p. 000)",
                                      item["text"])) + 4
        if used + cost <= room:
            taken.append(item)
            used += cost
    return taken, used


def _fill(template: str, values: Dict[str, str]) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), template)


def _head(text: str, tokens: int) -> str:
    return text if estimate_tokens(text) <= tokens else text[:max(0, tokens * 2)].rsplit("\n", 1)[0] + "\n[shortened]"


def _tail(text: str, tokens: int) -> str:
    return text if estimate_tokens(text) <= tokens else "[earlier messages left out]\n" + text[-max(1, tokens * 2):].split("\n", 1)[-1]
