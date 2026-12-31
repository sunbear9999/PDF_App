"""Board health: deterministic checks over a workspace's rollup facts.

Pure: plain dicts in, issue rows out, so tests and plugins can run it without Qt.
Each node dict carries ``id``, ``entity_type``, ``label``, ``properties``, ``metrics``
and ``state``; each relation dict carries ``source_id``, ``target_id``,
``relation_type`` and ``properties``. The metrics are the ones the rollup engine
already computed for the cards, so the check and the board always agree.

Plugins add checks with ``register_check(key, title, function)``; a check returns
issue rows built with ``issue(...)``.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable, Dict, Iterable, List, Sequence, Tuple

from core.models.ontology_model import EntityType
from core.ontology import rollup_contract as C

CLAIM_TYPES = {EntityType.CLAIM.value, EntityType.COUNTERARGUMENT.value}
ANSWERED_ENOUGH = 0.5

# Sub-steps for "Create to-do" on an open gap, by its kind.
GAP_STEPS: Dict[str, Tuple[str, ...]] = {
    "missing_evidence": ("Find a source that addresses it", "Connect the evidence on the board",
                         "Mark the gap resolved"),
    "missing_data": ("Find or collect the data", "Add it as a Data, Chart or Benchmark card",
                     "Mark the gap resolved"),
    "needs_verification": ("Check the claim against the original source", "Note what you found",
                           "Mark the gap resolved"),
    "conflicting_sources": ("Compare the conflicting sources", "Decide which is stronger and why",
                            "Mark the gap resolved"),
}
DEFAULT_GAP_STEPS = ("Work out what would close it", "Mark the gap resolved")


def issue(check: str, node: Dict[str, Any], detail: str, *, focus: Iterable[str] = (),
          todo_verb: str = "Fix", todo_steps: Sequence[str] = ()) -> Dict[str, Any]:
    """One row: the node it is about, why, which cards to focus, and its to-do wording."""
    node_id = node["id"]
    return {"check": check, "node_id": node_id, "label": node.get("label") or "Untitled",
            "detail": detail, "focus_ids": sorted({node_id, *focus}),
            "todo": {"verb": todo_verb, "steps": list(todo_steps), "note": detail}}


def _metrics(node) -> Dict[str, Any]:
    return node.get("metrics") or {}


def _is_preview(node) -> bool:
    return bool((node.get("state") or {}).get("preview"))


def _sources(nodes, relations, index):
    rows = []
    for node in nodes:
        if node["entity_type"] not in CLAIM_TYPES:
            continue
        metrics = _metrics(node)  # a source that only criticises does not back the claim
        count = metrics.get(C.METRIC_SUPPORTING_SOURCES, metrics.get(C.METRIC_SOURCES)) or 0
        contributors = (_metrics(node).get(C.METRIC_CONTRIBUTORS) or {})
        evidence = set(contributors.get("for", ())) | set(contributors.get("against", ()))
        if count == 0:
            rows.append(issue("sources", node, "No source backs this claim yet.", focus=evidence,
                              todo_verb="Find a source for", todo_steps=("Find a source that agrees",
                                                                         "Add the quote and connect it")))
        elif count == 1:
            rows.append(issue("sources", node, "Only one source backs this claim.", focus=evidence,
                              todo_verb="Find a second source for",
                              todo_steps=("Find an independent source", "Add the quote and connect it")))
    return rows


def _critiques(nodes, relations, index):
    rows, seen = [], set()
    for relation in relations:
        if C.spec_for(relation["relation_type"]).channel != C.CHANNEL_CRITIQUE:
            continue
        critic = index.get(relation["source_id"])
        if critic is None or critic["id"] in seen or _is_preview(critic):
            continue
        if (_metrics(critic).get(C.METRIC_REBUTTALS) or 0) == 0:
            seen.add(critic["id"])
            target = index.get(relation["target_id"])
            about = f" of “{target.get('label')}”" if target else ""
            rows.append(issue("critiques", critic, f"Critique{about} has no rebuttal.",
                              focus=[relation["target_id"]], todo_verb="Answer the critique",
                              todo_steps=("Decide whether the critique holds", "Add a Rebuts edge or revise the claim")))
    return rows


def _assumptions(nodes, relations, index):
    rows = []
    for node in nodes:
        if node["entity_type"] != EntityType.ASSUMPTION.value:
            continue
        status = _metrics(node).get(C.METRIC_ASSUMPTION_STATUS) or (node.get("properties") or {}).get("status")
        if str(status or "").lower() == "violated":
            scoped = [r["target_id"] for r in index["_out"].get(node["id"], ())]
            rows.append(issue("assumptions", node, f"Violated assumption; {len(scoped)} card(s) depend on it.",
                              focus=scoped, todo_verb="Rethink what rests on",
                              todo_steps=("Check each claim that assumes it", "Narrow or drop those claims")))
    return rows


def _questions(nodes, relations, index):
    rows = []
    for node in nodes:
        if node["entity_type"] != EntityType.QUESTION.value:
            continue
        score = _metrics(node).get(C.METRIC_COMPLETENESS)
        if score is None or float(score) >= ANSWERED_ENOUGH:
            continue
        answers = [r["source_id"] for r in index["_in"].get(node["id"], ())]
        rows.append(issue("questions", node, f"Only {int(round(float(score) * 100))}% answered.", focus=answers,
                          todo_verb="Answer", todo_steps=("Find evidence that answers it", "Connect it with Answers")))
    return rows


def _gaps(nodes, relations, index):
    rows = []
    for node in nodes:
        if node["entity_type"] != EntityType.GAP.value or (node.get("properties") or {}).get("resolved"):
            continue
        props = node.get("properties") or {}
        kind = str(props.get("gap_kind") or "")
        blocked = [r["target_id"] for r in index["_out"].get(node["id"], ())]
        priority = props.get("priority")
        detail = f"Open gap ({kind.replace('_', ' ') or 'unspecified'})" + (f", priority {priority}" if priority else "") + "."
        rows.append(issue("gaps", node, detail, focus=blocked, todo_verb="Close gap",
                          todo_steps=GAP_STEPS.get(kind, DEFAULT_GAP_STEPS)))
    return rows


def _lonely_quotes(nodes, relations, index):
    linked = set(index["_out"]) | set(index["_in"])
    return [issue("quotes", node, "This quote is connected to nothing.", todo_verb="Use the quote",
                  todo_steps=("Decide which claim it supports or challenges", "Connect it"))
            for node in nodes
            if node["entity_type"] in (EntityType.QUOTE.value, EntityType.EVIDENCE.value)
            and node["id"] not in linked and not _is_preview(node)]


Check = Callable[[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Dict[str, Any]]], List[Dict[str, Any]]]
CHECKS: List[Tuple[str, str, Check]] = [
    ("sources", "Claims with no or one source", _sources),
    ("critiques", "Critiques with no rebuttal", _critiques),
    ("assumptions", "Violated assumptions", _assumptions),
    ("questions", f"Questions under {int(ANSWERED_ENOUGH * 100)}% answered", _questions),
    ("gaps", "Open gaps", _gaps),
    ("quotes", "Quotes connected to nothing", _lonely_quotes),
]


def gap_issue(node: Dict[str, Any]) -> Dict[str, Any]:
    """The Open gaps row for one gap card ({} when it is resolved), for its own "Create to-do"."""
    rows = _gaps([node], [], {"_out": {}, "_in": {}})
    return rows[0] if rows else {}


def register_check(key: str, title: str, function: Check) -> None:
    """Add or replace a check (plugins)."""
    CHECKS[:] = [row for row in CHECKS if row[0] != key] + [(key, title, function)]


def check_board(nodes: List[Dict[str, Any]], relations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every check in order: ``[{"key", "title", "issues": [...]}]``; previews are left out."""
    nodes = [node for node in nodes if not _is_preview(node)]
    index = {node["id"]: node for node in nodes}
    relations = [r for r in relations if r["source_id"] in index and r["target_id"] in index]
    outgoing, incoming = defaultdict(list), defaultdict(list)
    for relation in relations:
        outgoing[relation["source_id"]].append(relation)
        incoming[relation["target_id"]].append(relation)
    index = dict(index, _out=outgoing, _in=incoming)  # one pass, so every check stays O(V+E)
    return [{"key": key, "title": title, "issues": function(nodes, relations, index)} for key, title, function in CHECKS]


def issue_count(report: List[Dict[str, Any]]) -> int:
    return sum(len(group["issues"]) for group in report)
