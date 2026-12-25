"""Board cards as compact text for a model: every fact that matters, no layout.

One line per card (``n1 claim[argument_role=thesis] text``), quotes with their source, page and note,
then one line per connection (``n2 supports n1``). Positions, colours, ids and default field values stay
out. When the cards do not fit, long texts are shortened first and only then are cards left out; both
are said in the text. ``id_map`` maps the short ids back to the real ones.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Sequence, Set, Tuple

from core.services.intelligence.context_sources import page_text
from core.utils.context_budget import estimate_tokens

DEFAULT_BUDGET_TOKENS = 1200
TEXT_LIMITS = (900, 450, 240, 120)      # tried in order until the cards fit
TITLE_CHARS = 60
MAX_OUTSIDE_LINKS = 12
QUOTE_TYPES = {"entity.quote", "entity.evidence"}
SKIPPED_FIELDS = {"title", "description", "condition_text", "confidence", "strength", "color"}


@dataclass
class CardText:
    text: str = ""
    id_map: Dict[str, str] = field(default_factory=dict)     # n1 -> real card id
    shortened: Set[str] = field(default_factory=set)         # short ids whose text was cut
    left_out: int = 0


def clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def clean_lines(text: str) -> str:
    """Prose without Markdown marks and blank lines: the marks cost tokens and say nothing here."""
    import re
    lines = (re.sub(r"[ \t]+", " ", re.sub(r"\*\*|__|`|^#+\s*", "", line)).strip() for line in str(text or "").splitlines())
    return "\n".join(line for line in lines if line and not re.fullmatch(r"[-=*_ ]{3,}", line))


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def type_name(type_key: str) -> str:
    """``entity.timeline_event`` -> ``timeline_event``: the name the model reads and writes."""
    return str(type_key or "entity.text").split(".", 1)[-1]


def card_parts(node) -> Tuple[str, str]:
    """(main text, note). A quote's main text is its exact wording; other cards have no separate note."""
    props = node.entity_properties or {}
    quote = clean(props.get("exact_text") or props.get("quote") or node.quote)
    note = clean(props.get("note_text") if props.get("note_text") is not None else node.note)
    if quote:
        return quote, "" if note == quote else note
    return clean(node.note) or note or clean(props.get("text") or props.get("title")), ""


def _source(node) -> str:
    props = node.entity_properties or {}
    title = clean(props.get("source_title") or props.get("doc_name"))
    path = node.pdf_path or props.get("pdf_path") or ""
    title = title or os.path.splitext(os.path.basename(str(path)))[0]
    page = page_text({"page": node.page_num}) if title else ""
    return ", ".join(part for part in (cut(title, TITLE_CHARS), page) if part)


def _fields(node, registry) -> str:
    blueprint = registry.get_entity_blueprint(node.entity_type) if registry else None
    props, shown = node.entity_properties or {}, []
    for item in getattr(blueprint, "fields", []) or []:
        value = props.get(item.key)
        if item.hidden or item.system or item.key in SKIPPED_FIELDS or value in (None, "", item.default):
            continue
        shown.append(f"{item.key}={cut(clean(value), 80)}")
    return f"[{'; '.join(shown)}]" if shown else ""


def _card_line(short: str, node, registry, limit: int) -> Tuple[str, bool]:
    text, note = card_parts(node)
    line = f"{short} {type_name(node.entity_type)}{_fields(node, registry)} "
    if (node.entity_type or "") in QUOTE_TYPES:
        source = _source(node)
        line += f'"{cut(text, limit)}"' + (f" ({source})" if source else "") + (f" note: {cut(note, limit)}" if note else "")
    else:
        line += cut(text, limit) or "(empty)"
    return line, len(text) > limit or len(note) > limit


def _link_lines(model, real_to_short: Dict[str, str], titles: Dict[str, str]) -> List[str]:
    inside, outside = [], []
    for edge in model.edges:
        source, target = real_to_short.get(edge.source), real_to_short.get(edge.target)
        if not source and not target:
            continue
        name = type_name(edge.relation_type)
        label = clean(edge.label)
        props = edge.relation_properties or {}
        detail = clean(props.get("description") or props.get("reasoning_note"))
        if not detail and name == "basic" and label.lower() not in {"", "connection", "basic"}:
            detail = label
        detail = f" ({cut(detail, 100)})" if detail else ""
        if source and target:
            inside.append(f"{source} {name} {target}{detail}")
        elif len(outside) < MAX_OUTSIDE_LINKS:
            other = titles.get(edge.target if source else edge.source, "")
            if other:
                outside.append(f'{source} {name} "{other}"' if source else f'"{other}" {name} {target}')
    return inside + outside


def render(model, selected_ids: Iterable[str], registry=None, budget_tokens: int = DEFAULT_BUDGET_TOKENS) -> CardText:
    """The selected cards of ``model`` with the connections that touch them."""
    wanted = {str(value) for value in selected_ids or []}
    nodes = [node for node in getattr(model, "nodes", []) or [] if node.id in wanted]
    if not nodes:
        return CardText()
    titles = {node.id: cut(card_parts(node)[0], TITLE_CHARS) for node in model.nodes}
    room = max(80, int(budget_tokens))
    for limit in TEXT_LIMITS:
        result = _attempt(model, nodes, titles, registry, limit)
        if estimate_tokens(result.text) <= room:
            return result
    while len(nodes) > 1 and estimate_tokens(result.text) > room:
        dropped = max(1, len(nodes) // 8)
        nodes = nodes[:-dropped]
        result = _attempt(model, nodes, titles, registry, limit, left_out=result.left_out + dropped)
    return result


def _attempt(model, nodes, titles, registry, limit: int, left_out: int = 0) -> CardText:
    result = CardText(left_out=left_out)
    lines = []
    for number, node in enumerate(nodes, 1):
        short = f"n{number}"
        result.id_map[short] = node.id
        line, was_cut = _card_line(short, node, registry, limit)
        lines.append(line)
        if was_cut:
            result.shortened.add(short)
    links = _link_lines(model, {real: short for short, real in result.id_map.items()}, titles)
    if links:
        lines += ["Connections:"] + links
    if left_out:
        lines.append(f"({left_out} more selected cards did not fit)")
    result.text = "\n".join(lines)
    return result


def other_cards(model, known_ids: Sequence[str], about: str, budget_tokens: int) -> Tuple[str, Dict[str, str]]:
    """Short titles of the board's other cards, closest to ``about`` first, so new cards can link to them."""
    known, about_words = set(known_ids), words(about)
    scored = []
    for order, node in enumerate(getattr(model, "nodes", []) or []):
        text = card_parts(node)[0]
        if node.id in known or not text:
            continue
        scored.append((-len(words(text) & about_words), order, node, text))
    lines, id_map, used = [], {}, 0
    for overlap, _order, node, text in sorted(scored, key=lambda item: item[:2]):
        line = f"b{len(id_map) + 1} {type_name(node.entity_type)} {cut(text, TITLE_CHARS)}"
        used += estimate_tokens(line)
        if used > budget_tokens or not overlap:
            break
        id_map[f"b{len(id_map) + 1}"] = node.id
        lines.append(line)
    return "\n".join(lines), id_map


def words(text: str) -> Set[str]:
    import re
    return {word for word in re.findall(r"[^\W\d_]{4,}|\d{4}", str(text or "").lower())}
