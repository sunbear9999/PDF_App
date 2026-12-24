"""Deterministic "Info" text for Reading list results.

Every sentence is built from facts stored on the result (scores, thresholds,
counts, page labels), never generated, so a saved list explains itself the same
way when reopened.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List

from core.services.intelligence.reading_list.models import KIND_ENTITY, ConceptTerm

STRENGTH_RULE = ("Strength is the mean over matched concepts of 0.5 + 0.5 × (score − threshold) / (1 − threshold) "
                 "for each concept's best hit, plus up to +0.10 for repeated hits.")


def _q(text: str) -> str:
    return f"“{text}”"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def term_label(term: ConceptTerm) -> str:
    return _q(term.text) + (" (general)" if term.scope == "general" else "")


def explain_entity(entity: Dict[str, Any], term: ConceptTerm) -> str:
    via = entity.get("via")
    if via == "exact name":
        how = "same name"
    elif via == "alias":
        how = f"alias {_q(term.text)}"
    elif via == "meaning":
        how = f"similar meaning, cosine {entity['score']:.2f} (threshold {entity['threshold']:.2f})"
    else:
        how = f"similar spelling ({entity['score']:.2f})"
    return (f"{_q(term.text)} matched the entity {_q(entity.get('name', ''))} by {how}; "
            f"{_plural(int(entity.get('mentions_in_scope') or 0), 'mention')} in scope.")


def explain_hit(best: Dict[str, Any], term: ConceptTerm, place: str) -> str:
    if best["kind"] == KIND_ENTITY:
        name = _q(best.get("entity_name") or "")
        if best["via"] in ("exact name", "alias"):
            return f"{_q(term.text)}: entity {name} named on {place} ({best['via']})."
        return (f"{_q(term.text)}: entity {name} on {place}, name {best['score']:.2f} similar "
                f"(threshold {best['threshold']:.2f}).")
    return (f"{_q(term.text)}: passage on {place} is {best['score']:.2f} similar "
            f"(threshold {best['threshold']:.2f}).")


def explain_range(window: Dict[str, Any], terms: List[ConceptTerm], place: Callable[[int], str],
                  span_text: str) -> List[str]:
    covered = [terms[int(t)] for t in window["terms"]]
    lines = [f"Covers {len(covered)} of {len(terms)} concepts in {span_text} "
             f"({_plural(window['span'], 'unit' if window['unit_kind'] != 'page' else 'page')}, "
             f"{_plural(window['hit_count'], 'hit')})."]
    for term_index, best in sorted(window.get("best", {}).items(), key=lambda kv: int(kv[0])):
        count = window["term_hits"].get(term_index, 0)
        lines.append(explain_hit(best, terms[int(term_index)], place(best["unit"]))
                     + (f" {_plural(count, 'hit')} in this range." if count > 1 else ""))
    missing = [term_label(t) for i, t in enumerate(terms) if i not in {int(x) for x in window["terms"]}]
    if missing:
        lines.append("Not found here: " + ", ".join(missing) + ".")
    if window.get("section"):
        lines.append(f"Section: {window['section']}.")
    lines.append(f"Strength {window['strength']:.2f}. " + STRENGTH_RULE)
    return lines


def explain_source(rec: Dict[str, Any], terms: List[ConceptTerm], source_name: Callable[[str], str]) -> List[str]:
    lines = []
    for term_index, signal in sorted(rec.get("title_terms", {}).items(), key=lambda kv: int(kv[0])):
        term = terms[int(term_index)]
        if signal["via"] == "words":
            lines.append(f"Title contains {_q(signal.get('name') or term.text)} (for {_q(term.text)}).")
        else:
            lines.append(f"Title is {signal['score']:.2f} similar to {_q(term.text)}.")
    if rec.get("context_count"):
        names = ", ".join(_q(terms[i].text) for i in rec.get("context_terms") or [])
        places = []
        for context in rec.get("context") or []:
            page = context.get("page")
            places.append(source_name(context["source_id"]) + (f" p. {page + 1}" if isinstance(page, int) else ""))
        more = "…" if rec["context_count"] > len(places) else ""
        lines.append(f"Cited {rec['context_count']}× in the same paragraph as hits for {names}"
                     f" ({'; '.join(dict.fromkeys(places))}{more}).")
    lines.append(f"Cited {_plural(int(rec.get('citing_passages') or 0), 'time')} by "
                 f"{_plural(int(rec.get('citing_sources') or 0), 'source')} in scope.")
    if rec.get("in_range"):
        lines.append("One of these citations is inside a suggested reading range.")
    if rec.get("known"):
        lines.append(f"{rec['known']}: you may already have this work.")
    return lines
