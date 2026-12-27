"""Things in a project that a walkthrough step can point at, by a name the author chose.

``objects.json`` maps that name to a kind and the id the object has in the project. Ids stay the
same when a project is copied, moved or opened on another system.
"""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Any, Iterator, NamedTuple, Optional

NAME = re.compile(r"[a-z0-9]+(?:[_-][a-z0-9]+)*")
DOCUMENT, HIGHLIGHT, CARD, LINK, EXTRACTED, ENTITY = "document", "highlight", "card", "link", "extracted", "entity"
KINDS = {
    DOCUMENT: "a source in the library",
    HIGHLIGHT: "a highlight or annotation in a document",
    CARD: "a card on a workspace board: a claim, a concept, a piece of evidence …",
    LINK: "a line between two cards",
    EXTRACTED: "a passage, claim, citation … found by processing",
    ENTITY: "a person, organization, place or concept in the Intelligence Dock",
}


class ProjectObject(NamedTuple):
    kind: str
    id: str
    label: str
    place: dict[str, Any]           # what opening it needs: path and page, or board


def _data(raw: Any) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _short(*texts: Any) -> str:
    text = next((str(item) for item in texts if item and str(item).strip()), "")
    text = " ".join(text.split())
    return text if len(text) <= 90 else text[:89] + "…"


def _card(row: tuple) -> ProjectObject:
    identity, kind, raw, board = row
    data = _data(raw)
    label = _short(data.get("title"), data.get("label"), data.get("name"), data.get("text"), data.get("quote"),
                   data.get("note_text"), data.get("note"))
    return ProjectObject(CARD, identity, f"{str(kind).removeprefix('entity.')}: {label}", {"board": board})


# kind → (query without its id condition, id column, order, row → object)
_READ = {
    DOCUMENT: ("SELECT id, path, title FROM sources WHERE 1", "id", "title",
               lambda r: ProjectObject(DOCUMENT, r[0], _short(r[2], r[1]), {"path": r[1], "source_id": r[0]})),
    HIGHLIGHT: ("SELECT id, doc_id, page_num, text_content, note_content FROM highlights WHERE 1", "id", "doc_id, page_num",
                lambda r: ProjectObject(HIGHLIGHT, r[0], _short(r[3], r[4]), {"path": r[1], "page": r[2]})),
    CARD: ("SELECT e.id, e.entity_type, e.properties, m.view_id FROM entities e "
           "JOIN view_entity_meta m ON m.entity_id = e.id WHERE 1", "e.id", "m.view_id, e.entity_type", _card),
    LINK: ("SELECT r.id, r.relation_type, r.source_id, m.view_id FROM relations r "
           "JOIN view_entity_meta m ON m.entity_id = r.source_id WHERE 1", "r.id", "m.view_id, r.relation_type",
           lambda r: ProjectObject(LINK, r[0], str(r[1]).removeprefix("relation."), {"card": r[2], "board": r[3]})),
    EXTRACTED: ("SELECT artifact_id, artifact_type, exact_text FROM intelligence_artifacts "
                "WHERE artifact_type != 'entity'", "artifact_id", "artifact_type",
                lambda r: ProjectObject(EXTRACTED, r[0], f"{r[1]}: {_short(r[2])}", {})),
    ENTITY: ("SELECT artifact_id, exact_text, normalized_text FROM intelligence_artifacts "
             "WHERE artifact_type = 'entity'", "artifact_id", "exact_text",
             lambda r: ProjectObject(ENTITY, r[0], _short(r[1], r[2]), {"name": _short(r[1], r[2])})),
}


def find(conn: sqlite3.Connection, kind: str, identity: str) -> Optional[ProjectObject]:
    if kind not in _READ:
        return None
    query, column, _order, build = _READ[kind]
    row = conn.execute(f"{query} AND {column} = ? LIMIT 1", (identity,)).fetchone()
    return build(tuple(row)) if row is not None else None


def listing(conn: sqlite3.Connection, kind: str, text: str = "") -> Iterator[ProjectObject]:
    """Every object of a kind whose label contains ``text``; for the author choosing ids."""
    query, _column, order, build = _READ[kind]
    for row in conn.execute(f"{query} ORDER BY {order}"):
        item = build(tuple(row))
        if text.casefold() in item.label.casefold():
            yield item


def objects_problems(data: Any) -> list[str]:
    """Mistakes in ``objects.json`` itself."""
    if not isinstance(data, dict):
        return ["objects.json must map names to objects."]
    problems = []
    for name, entry in data.items():
        if not NAME.fullmatch(name):
            problems.append(f"objects.json: '{name}' may only use small letters, digits, '-' and '_'.")
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"]:
            problems.append(f"objects.json: '{name}' needs an 'id'.")
        elif entry.get("kind") not in KINDS:
            problems.append(f"objects.json: the kind of '{name}' must be one of {', '.join(KINDS)}.")
    return problems
