"""Verify action for cards an AI or embedding tool suggested.

A card needs verification only when its saved state says it is unverified. What the user makes is verified
from the start; see "Verification" in ``gui/workspace/rules.md``.
"""
from __future__ import annotations

from typing import Any, Iterable, List

from gui.icons import with_icon

ACTION_ID = "workspace.verify_cards"
LABEL = "Mark as Verified"


def unverified(nodes: Iterable[Any]) -> List[Any]:
    return [node for node in nodes if node is not None and node.should_show_verify_action()]


def verify(view, nodes: Iterable[Any]) -> int:
    """Mark the unverified cards among ``nodes`` as verified, as one undo step."""
    waiting = unverified(nodes)
    if not waiting:
        return 0
    view.save_state_for_undo()
    pm = view._pm()
    for node in waiting:
        node.is_verified = True
        node.refresh_verify_button()
        node.refresh_layout()
        node.update()
        if pm:
            pm.set_node_verification(node.node_id, True)
        view._emit_node_updated(node.node_id, {
            "is_verified": 1, "node_origin": node.node_origin, "entity_state": dict(node.entity_state)})
    view._mark_workspace_dirty(autosave=True)
    return len(waiting)


def add_menu_item(menu, view, nodes: Iterable[Any]) -> None:
    waiting = unverified(nodes)
    if not waiting:
        return
    label = LABEL if len(waiting) == 1 else f"Mark {len(waiting)} Cards as Verified"
    action = with_icon(menu.addAction(label), "check")
    action.setToolTip("You have checked this suggestion against its source.")
    action.triggered.connect(lambda *_: verify(view, waiting))
