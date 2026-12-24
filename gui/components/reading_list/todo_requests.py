"""To-do requests built from Reading List results (pure: dicts in, ``TodoAddRequest`` dicts out).

A recommended work becomes a "Sources to find" item, a reading range a "Passages to read"
item, and a whole list a "Reading lists" container whose children are its ranges (and,
optionally, its sources). Each carries a stable ``link.ref`` so adding it again is
recognised; adding a whole list again offers only its new children.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


def _names(indices, terms: List[str]) -> str:
    return ", ".join(f"“{terms[i]}”" for i in indices or [] if isinstance(i, int) and i < len(terms))


def _origin(names: str) -> Dict[str, str]:
    return {"action": "reading_list",
            "label": f"Added from the Reading List ({names})" if names else "Added from the Reading List"}


def source_todo_request(rec: Dict[str, Any], terms: List[str], titles: Dict[str, str]) -> Dict[str, Any]:
    """The "Add to To-do" request for a recommended work (group: Sources to find)."""
    from core.services.todo.exporting import work_key
    authors = ", ".join(str(a) for a in (rec.get("authors") or [])[:3])
    title = rec.get("title") or rec.get("raw") or "Untitled work"
    head = f"{authors} ({rec.get('year')})." if authors and rec.get("year") else (f"{authors}." if authors else "")
    cited, citing = "", ""
    if rec.get("context"):
        first = rec["context"][0]
        page, citing = first.get("page"), first.get("source_id") or ""
        cited = f"Cited in {titles.get(citing, 'a source')}" + (f" p. {page + 1}" if isinstance(page, int) else "")
    names = _names(rec.get("terms"), terms)
    note = "\n".join(part for part in (cited, f"Reading list: {names}" if names else "", rec.get("doi") or "") if part)
    return {"title": " ".join(part for part in ("Find:", head, title) if part), "kind": "source_to_find",
            "note": note,
            "link": {"ref": work_key(rec.get("doi") or "", title), "doi": rec.get("doi") or "", "title": title,
                     "authors": list(rec.get("authors") or [])[:10], "year": rec.get("year"), "source_id": citing,
                     "artifact_id": rec.get("jump_artifact_id") or ""},
            "origin": _origin(names)}


def range_ref(window: Dict[str, Any]) -> str:
    return f"{window.get('source_id') or ''}:{window.get('unit_kind') or 'page'}:{window.get('start')}-{window.get('end')}"


def range_todo_request(window: Dict[str, Any], terms: List[str]) -> Dict[str, Any]:
    """The request for one reading range (group: Passages to read). Ticking it is suggested once it is opened."""
    place = window.get("place") or ""
    source = window.get("source_title") or "a source"
    names = _names(window.get("terms"), terms)
    lines = [f"Covers {names}" if names else "", f"Section: {window['section']}" if window.get("section") else ""]
    return {"title": f"Read {place} — {source}".strip(), "kind": "reading_range",
            "note": "\n".join(line for line in lines if line),
            "link": {"ref": range_ref(window), "source_id": window.get("source_id") or "",
                     "artifact_id": window.get("jump_artifact_id") or "", "unit_kind": window.get("unit_kind") or "",
                     "start": window.get("start"), "end": window.get("end"), "place": place},
            "origin": _origin(names)}


def list_ref(terms: List[str], saved_id: str = "") -> str:
    if saved_id:
        return f"saved:{saved_id}"
    from core.services.todo.exporting import normalise_key
    return "terms:" + "|".join(sorted(normalise_key(t) for t in terms if t))


def list_todo_request(result: Dict[str, Any], *, saved_id: str = "", saved_name: str = "",
                      with_sources: bool = True, limit: Optional[int] = 25) -> Dict[str, Any]:
    """A whole list as one container (group: Reading lists); its ranges, then its sources, are the children."""
    terms = [t["text"] for t in (result.get("request") or {}).get("terms") or []]
    titles = result.get("source_titles") or {}
    children = [range_todo_request(w, terms) for w in (result.get("ranges") or [])[:limit]]
    if with_sources:
        children += [source_todo_request(r, terms, titles) for r in (result.get("sources") or [])[:limit]]
    label = saved_name or ", ".join(terms) or "Reading list"
    return {"title": f"Reading list: {label}", "kind": "reading_list",
            "note": f"Concepts: {', '.join(terms)}" if terms else "",
            "link": {"ref": list_ref(terms, saved_id), "saved_list_id": saved_id, "terms": terms},
            "children": children, "append_new_children": False, "origin": _origin(_names(range(len(terms)), terms))}
