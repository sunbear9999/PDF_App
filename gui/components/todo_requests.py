"""To-do requests for the app's add points (pure: plain data in, ``TodoAddRequest`` dicts out).

Each builder gives the kind (which names the default group), a stable ``link.ref`` (the
duplicate key: adding the same thing again only adds a new note), a ``link`` the To-do
dock can open, and, for live kinds, the ``widget`` spec the detail pane rebuilds. Keep
them pure so plugins and tests can call them without a running app.
"""
from __future__ import annotations

import hashlib
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

QUOTE_CHARS = 600
TITLE_QUOTE_CHARS = 80

# Presets offered when a workspace claim is added: label -> sub-steps.
CLAIM_PRESETS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("Find evidence", ()),
    ("Find agreeing sources", ("Find a source that agrees", "Note how strongly it agrees")),
    ("Find disagreeing sources", ("Find a source that disagrees", "Note the grounds of disagreement")),
    ("Find counter-evidence", ("Look for data or cases that cut against it", "Decide whether the claim survives")),
    ("Agreement and disagreement", ("Find a source that agrees", "Find a source that disagrees",
                                    "Weigh the two")),
)


def _short(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _digest(*parts: Any) -> str:
    return hashlib.sha1("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


def _origin(action: str, label: str) -> Dict[str, str]:
    return {"action": action, "label": label}


# ------------------------------------------------------------------- entities
def entity_request(row: Dict[str, Any], *, note: str = "") -> Dict[str, Any]:
    """An entity to investigate. ``row`` is an entity artifact row or a lookup result
    (``artifact_id``, ``name``/``exact_text``, ``entity_type``/``metadata.entity_type``)."""
    from core.models.entity_categories import type_label
    meta = row.get("metadata") or {}
    name = row.get("name") or row.get("exact_text") or "Entity"
    kind = row.get("entity_type") or meta.get("entity_type") or ""
    label = row.get("type_label") or (type_label(kind) if kind else "")
    # The canonical artifact id is what every add point has (rows, selection lookups, inspectors).
    ref = f"entity:{row['artifact_id']}" if row.get("artifact_id") else f"name:{kind}|{name.casefold()}"
    return {"title": f"Investigate {name}" + (f" ({label})" if label else ""), "kind": "entity", "note": note,
            "link": {"ref": ref, "artifact_id": row.get("artifact_id") or "", "name": name, "entity_type": kind},
            "widget": {"type": "entity_chip", "artifact_id": row.get("artifact_id") or "", "name": name,
                       "type_label": label},
            "origin": _origin("entity", "Added from Intelligence")}


def merge_ref(first_id: str, second_id: str) -> str:
    return "|".join(sorted((str(first_id), str(second_id))))


def merge_request(source: Dict[str, Any], target: Dict[str, Any], *, reason: str = "") -> Dict[str, Any]:
    """A merge to decide later: ticked automatically once the pair is merged or kept apart."""
    first = source.get("exact_text") or source.get("name") or "first entity"
    second = target.get("exact_text") or target.get("name") or "second entity"
    ids = (source.get("artifact_id") or "", target.get("artifact_id") or "")
    return {"title": f"Decide: merge “{first}” into “{second}”?", "kind": "merge_review",
            "note": reason,
            "link": {"ref": merge_ref(*ids), "artifact_id": ids[0], "target_id": ids[1]},
            "widget": {"type": "merge_decision", "artifact_id": ids[0], "target_id": ids[1],
                       "first": first, "second": second, "reason": reason},
            "origin": _origin("merge_review", "Added from a merge suggestion")}


# ------------------------------------------------------------------- passages
def passage_request(text: str, *, path: str = "", source_id: str = "", page: Optional[int] = None,
                    source_title: str = "", artifact_id: str = "") -> Dict[str, Any]:
    """Highlighted text to follow up (group: Passages to follow up), shown as a quote."""
    quote = _short(text, QUOTE_CHARS)
    where = (f"p. {page + 1}" if isinstance(page, int) and page >= 0 else "")
    origin = " ".join(part for part in (source_title, where) if part)
    return {"title": f"Follow up: “{_short(text, TITLE_QUOTE_CHARS)}”", "kind": "passage",
            "link": {"ref": _digest(source_id or path, page, quote.casefold()), "path": path, "source_id": source_id,
                     "page": page, "artifact_id": artifact_id},
            "widget": {"type": "quote", "text": quote, "where": origin},
            "origin": _origin("passage", f"Highlighted in {origin}" if origin else "Highlighted in the reader")}


# --------------------------------------------------------------------- claims
def claim_request(node_id: str, text: str, *, preset: str = "", steps: Sequence[str] = (), note: str = "",
                  path: str = "", source_id: str = "", page: Optional[int] = None) -> Dict[str, Any]:
    """A workspace claim to find evidence for; a preset adds its sub-steps."""
    steps = list(steps) or list(dict(CLAIM_PRESETS).get(preset, ()))
    verb = preset or "Find evidence"
    return {"title": f"{verb}: “{_short(text, TITLE_QUOTE_CHARS)}”", "kind": "claim", "note": note,
            "steps": steps,
            "link": {"ref": f"node:{node_id}" if node_id else _digest(text), "node_id": node_id, "path": path,
                     "source_id": source_id or "", "page": page},
            "widget": {"type": "quote", "text": _short(text, QUOTE_CHARS), "where": "Workspace"},
            "origin": _origin("workspace", "Added from the workspace")}


# --------------------------------------------------------------- search terms
def term_ref(term: str) -> str:
    from core.services.todo.exporting import normalise_key
    return "term:" + normalise_key(term)


def term_request(term: str, description: str = "", angle: str = "",
                 buttons: Iterable[Tuple[str, str]] = ()) -> Dict[str, Any]:
    """A search to try later, kept as a live card with the same search buttons."""
    return {"title": f"Search: {_short(term, 120)}", "kind": "search_term", "note": description,
            "link": {"ref": term_ref(term), "term": term},
            "widget": {"type": "term_card", "term": term, "description": description, "angle": angle,
                       "buttons": [list(b) for b in buttons]},
            "origin": _origin("search_terms", "Saved from the search-term cards")}


def claim_preset_labels() -> List[str]:
    return [label for label, _steps in CLAIM_PRESETS]


# ---------------------------------------------------- cited works, notes, writing
def cited_work_request(entry: Any, citing_title: str = "", citing_source_id: str = "") -> Dict[str, Any]:
    """A work in a source's bibliography (Citations → "Cited works to To-do"); same ref as the Reading List's."""
    from core.services.todo.exporting import work_key
    get = (lambda key: entry.get(key)) if isinstance(entry, dict) else (lambda key: getattr(entry, key, None))
    authors = [str(a) for a in (get("authors") or [])][:10]
    title = get("title") or get("raw_text") or "Untitled work"
    year, doi = get("year") or "", get("doi") or ""
    head = f"{', '.join(authors[:3])} ({year})." if authors and year else (f"{', '.join(authors[:3])}." if authors else "")
    note = "\n".join(p for p in (f"Cited in {citing_title}" if citing_title else "", _short(get("raw_text") or "", 400),
                                  doi) if p)
    return {"title": _short(" ".join(p for p in ("Find:", head, str(title)) if p), 300), "kind": "source_to_find",
            "note": note, "link": {"ref": work_key(doi, str(title)), "doi": doi, "title": str(title), "year": year,
                                   "authors": authors, "source_id": citing_source_id},
            "origin": _origin("citations", f"From the bibliography of {citing_title}" if citing_title
                              else "From a bibliography")}


def note_request(annot_id: Any, subject: str, comment: str = "", path: str = "", page: Optional[int] = None,
                 source_title: str = "") -> Dict[str, Any]:
    """A note to develop (Notes dock). The quote card keeps the highlighted words."""
    head = _short(comment or subject, TITLE_QUOTE_CHARS) or "Untitled note"
    where = " ".join(p for p in (source_title, f"p. {page + 1}" if isinstance(page, int) else "") if p)
    return {"title": f"Develop note: “{head}”", "kind": "note", "note": comment,
            "link": {"ref": f"note:{annot_id}", "annot_id": annot_id, "path": path, "page": page},
            "widget": {"type": "quote", "text": _short(subject, QUOTE_CHARS), "where": where},
            "origin": _origin("notes", "Added from the Notes list")}


def writing_request(essay_id: str, essay_title: str, selection: str = "") -> Dict[str, Any]:
    """Something to revise in an essay: the selected passage, or the essay as a whole."""
    name = essay_title or "Untitled essay"
    if selection.strip():
        return {"title": f"Revise: “{_short(selection, TITLE_QUOTE_CHARS)}”", "kind": "writing",
                "link": {"ref": f"essay:{essay_id}:{_digest(selection.casefold())}", "essay_id": essay_id},
                "widget": {"type": "quote", "text": _short(selection, QUOTE_CHARS), "where": name},
                "origin": _origin("essay", f"Added from the essay “{name}”")}
    return {"title": f"Work on “{name}”", "kind": "writing", "link": {"ref": f"essay:{essay_id}", "essay_id": essay_id},
            "origin": _origin("essay", f"Added from the essay “{name}”")}


def chat_claim_request(text: str, where: str = "chat") -> Dict[str, Any]:
    """A sentence from a chat answer to check against the sources."""
    return {"title": f"Verify: “{_short(text, TITLE_QUOTE_CHARS)}”", "kind": "chat_claim",
            "link": {"ref": "chat:" + _digest(" ".join(text.casefold().split()))},
            "widget": {"type": "quote", "text": _short(text, QUOTE_CHARS), "where": f"Research Assistant {where}"},
            "origin": _origin("chat", "Added from a Research Assistant answer")}


def concept_request(term: str) -> Dict[str, Any]:
    """A research-focus concept to explore; its card runs the Reading List on it."""
    from core.services.todo.exporting import normalise_key
    term = " ".join(str(term or "").split())
    return {"title": f"Explore: {_short(term, 120)}", "kind": "concept",
            "link": {"ref": "concept:" + normalise_key(term), "term": term},
            "widget": {"type": "concept_chip", "term": term},
            "origin": _origin("reading_list", "Added from the Reading List concepts")}
