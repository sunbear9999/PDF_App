"""Argument focus and superseded dimming: card and edge opacity on the board.

* **Show argument tree** on a Claim, Question or Section focuses every card whose
  rollup reaches it: a walk *against* edge direction over edges that have a rollup
  channel (Supports, Contradicts, Critiques, Answers, Synthesizes, Scopes, Blocks…),
  the same edges the rollup engine counts. O(V+E).
* **Clicking a badge** (For, Against, Critiques, Sources) focuses the cards the
  rollup engine counted for it (``METRIC_CONTRIBUTORS``) plus the cards they came via.
* Everything else fades; **Esc** clears the focus.
* Without a focus, superseded cards are dimmed so they read as out of date.

Opacity is the only thing changed, so focus never alters the board's data or undo.
"""
from __future__ import annotations

from collections import defaultdict, deque
from typing import Dict, Iterable, List, Optional, Set

from core.models.ontology_model import EntityType
from core.ontology import rollup_contract as C
from gui.icons import with_icon

FADED = 0.15
SUPERSEDED = 0.45
TREE_TYPES = {EntityType.CLAIM.value, EntityType.COUNTERARGUMENT.value, EntityType.QUESTION.value,
              EntityType.SECTION.value}
BADGE_BUCKETS = {C.METRIC_FOR: ("for",), C.METRIC_AGAINST: ("against",), C.METRIC_AGAINST_LEGACY: ("against",),
                 C.METRIC_CRITIQUE: ("critique",), C.METRIC_SOURCES: ("for", "against", "critique")}


def _metrics(node) -> Dict:
    return (getattr(node, "entity_properties", {}) or {}).get("computed_metrics") or {}


def _channel(view, relation_type: str) -> str:
    registry = getattr(getattr(view, "_ctx", None), "ontology_registry", None)
    blueprint = None
    if registry is not None:
        try:
            blueprint = registry.get_relation_blueprint(relation_type)
        except Exception:
            blueprint = None
    return C.spec_for(relation_type, blueprint).channel


def active(view) -> Optional[Set[str]]:
    return getattr(view, "_argument_focus", None) or None


def tree_ids(view, root_id: str) -> Set[str]:
    """``root_id`` and every card whose rollup flows into it."""
    incoming: Dict[str, List[str]] = defaultdict(list)
    channels: Dict[str, str] = {}
    for edge in getattr(view, "edges", []):
        source, dest = getattr(edge, "source_node", None), getattr(edge, "dest_node", None)
        if source is None or dest is None:
            continue
        kind = getattr(edge, "relation_type", "")
        if kind not in channels:
            channels[kind] = _channel(view, kind)
        if channels[kind] != C.CHANNEL_NONE:
            incoming[dest.node_id].append(source.node_id)
    seen, queue = {root_id}, deque([root_id])
    while queue:
        for source_id in incoming.get(queue.popleft(), ()):
            if source_id not in seen:
                seen.add(source_id)
                queue.append(source_id)
    return seen


def badge_ids(node, key: str) -> Set[str]:
    """The cards behind one badge, plus the cards they came via."""
    contributors = _metrics(node).get(C.METRIC_CONTRIBUTORS) or {}
    ids = {node.node_id}
    for bucket in BADGE_BUCKETS.get(key, ()):
        ids.update(contributors.get(bucket) or ())
    if len(ids) > 1:
        ids.update(contributors.get("via") or ())
    return ids


def is_focus_badge(key: str) -> bool:
    return key in BADGE_BUCKETS


def focus(view, node_ids: Iterable[str], title: str = "") -> int:
    ids = {node_id for node_id in node_ids if node_id in getattr(view, "nodes", {})}
    if not ids:
        return 0
    view._argument_focus = ids
    apply_opacity(view)
    bus = getattr(view, "bus", None)
    if bus is not None and hasattr(bus, "status_message_requested"):
        label = f"{title}: " if title else "Argument focus: "
        bus.status_message_requested.emit(f"{label}{len(ids)} card(s). Press Esc to show the whole board.", 5000)
    return len(ids)


def clear(view) -> bool:
    if not active(view):
        return False
    view._argument_focus = None
    apply_opacity(view)
    return True


def show_tree(view, node) -> int:
    return focus(view, tree_ids(view, node.node_id), "Argument tree")


def focus_badge(view, node, key: str) -> int:
    ids = badge_ids(node, key)
    if len(ids) <= 1:
        return 0
    return focus(view, ids, "Behind this badge")


def apply_opacity(view) -> None:
    """Focus fades the rest; with no focus, superseded cards are dimmed."""
    chosen = active(view)
    opacity: Dict[str, float] = {}
    for node_id, node in getattr(view, "nodes", {}).items():
        superseded = bool(_metrics(node).get(C.METRIC_SUPERSEDED_BY))
        value = SUPERSEDED if superseded else 1.0
        if chosen is not None and node_id not in chosen:
            value = FADED
        opacity[node_id] = value
        if abs(node.opacity() - value) > 1e-3:
            node.setOpacity(value)
    for edge in getattr(view, "edges", []):
        source, dest = getattr(edge, "source_node", None), getattr(edge, "dest_node", None)
        if source is None or dest is None:
            continue
        value = min(opacity.get(source.node_id, 1.0), opacity.get(dest.node_id, 1.0))
        if abs(edge.opacity() - value) > 1e-3:
            edge.setOpacity(value)


def add_menu_items(menu, view, node) -> None:
    if getattr(node, "entity_type", "") in TREE_TYPES:
        action = with_icon(menu.addAction("Show Argument Tree"), "tree")
        action.setToolTip("Fade everything except the cards whose evidence reaches this one. Esc clears.")
        action.triggered.connect(lambda _=False: show_tree(view, node))
    if active(view):
        with_icon(menu.addAction("Show Whole Board"), "box").triggered.connect(lambda _=False: clear(view))
