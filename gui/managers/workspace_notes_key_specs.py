"""KeySpecs and hover descriptions for the workspace overhaul and the small note box.

Appended to ``build_builtin_key_specs()`` and ``action_tooltips.TIPS`` (keybinding_registry.py
is already long). Every action bound with ``bind_artifact_action`` or ``KeybindingRegistry.bind``
needs a spec here, or ``bind()`` refuses it.
"""
from __future__ import annotations

from typing import Dict, List

# (action_id, label, scope, description, default_key)
_SPECS = (
    ("intelligence.inbox.select_page", "Select Whole Inbox Page", "intelligence",
     "Select every record on the current Inbox page.", ""),
    ("intelligence.inbox.add_all", "Add All Remaining Inbox Records", "intelligence",
     "Add every record not yet on this board, 25 at a time; press again to stop.", ""),
    ("notes.popover.save", "Save Note", "notes", "Save the note in the small note box.", ""),
    ("notes.popover.close", "Close Note Box", "notes", "Close the small note box, keeping the highlight.", ""),
    ("notes.popover.delete", "Delete Highlight", "notes", "Delete this highlight and its note (Undo brings it back).", ""),
    ("notes.popover.add_to_board", "Add to Workspace", "notes", "Put this note on the open board as a card.", ""),
    ("notes.popover.previous", "Previous Overlapping Note", "notes", "Show the previous note under the click.", ""),
    ("notes.popover.next", "Next Overlapping Note", "notes", "Show the next note under the click.", ""),
    ("notes.popover.open_dock", "Open Note in Notes", "notes", "Show this note in the Notes dock.", ""),
    ("intelligence.send_to_workspace", "Send to Workspace", "intelligence",
     "Put the selected entities, claims or mentions on the current board.", ""),
    ("intelligence.send_with_evidence", "Send to Workspace with Evidence", "intelligence",
     "Send the selection with up to three supporting quotes each, already connected.", ""),
    ("intelligence.pick_for_workspace", "Choose Entities for Workspace", "intelligence",
     "Search, sort and filter project entities, then add the chosen ones to the board.", ""),
    ("workspace.expand_mentions", "Expand Mentions", "workspace",
     "Show ten mentions of this entity as preview quotes beside it.", ""),
    ("workspace.preview.keep_all", "Keep All Previews", "workspace", "Keep every preview quote of this entity.", ""),
    ("workspace.preview.dismiss_all", "Dismiss Remaining Previews", "workspace",
     "Remove the preview quotes of this entity that were not kept.", ""),
    ("workspace.add_source", "Add Source or Image", "workspace",
     "Add a project source, or import an image file as a Chart card.", ""),
    ("workspace.connect_tool", "Connect Tool", "workspace",
     "Turn the Connect tool on or off: drag from one card to another to connect them.", "Ctrl+Shift+C"),
    ("workspace.board_health", "Board Health", "workspace",
     "Check the board for weak claims, unanswered critiques, open gaps and loose quotes.", ""),
    ("workspace.argument_tree", "Show Argument Tree", "workspace",
     "Fade everything except the cards whose evidence reaches the selected claim, question or section.", ""),
    ("workspace.clear_focus", "Show Whole Board", "workspace",
     "Clear the argument focus so every card is shown again (Esc on the board does the same).", ""),
    ("workspace.find_evidence", "Find Evidence", "workspace",
     "Search the project index with the selected claim or question and list candidate passages to read.", ""),
    ("workspace.verify_cards", "Mark Cards as Verified", "workspace",
     "Mark the selected AI or search suggestions as checked by you.", ""),
    ("viewer.data_select", "Data Select", "pdf_viewer",
     "Drag around a chart or table in any source: save it as a chart card, approximate its data "
     "with a vision model, or send a table to the Data Dock.", ""),
)

TIPS: Dict[str, str] = {
    "intelligence.inbox.select_page": "Select every record on this page.",
    "intelligence.inbox.add_all": "Add every note not on this board yet, in batches of 25. Press again to stop.",
    "notes.popover.save": "Save the note (Enter). Shift+Enter starts a new line.",
    "notes.popover.close": "Close (Esc). The highlight stays.",
    "notes.popover.delete": "Delete this highlight and its note. Undo is offered right after.",
    "notes.popover.add_to_board": "Put this note on the open board as a card, without going through the Inbox.",
    "notes.popover.open_dock": "Show this note in the Notes dock.",
    "intelligence.send_to_workspace": "Put the selected rows on the current board. Rows already there are focused, not copied.",
    "intelligence.send_with_evidence": "Send with up to three supporting quotes each, connected by the best-fitting link.",
    "intelligence.pick_for_workspace": "Search, sort and filter entities, then add the chosen ones to the board.",
    "workspace.expand_mentions": "Show ten mentions as preview quotes in a column beside this entity.",
    "workspace.add_source": "Add a project source, or an image (PNG/JPG) as a Chart card with its source.",
    "workspace.connect_tool": "Drag from one card to another to connect them; Esc cancels. Alt+drag from a card's edge connects once.",
    "workspace.board_health": "List weak spots on this board, each with Focus and Create to-do. No AI involved.",
    "workspace.argument_tree": "Fade everything outside the selected card's argument. Esc shows the whole board.",
    "workspace.clear_focus": "Show every card again after an argument focus.",
    "workspace.find_evidence": "Semantic search of the project with this card's text, reranked; candidates only, "
                               "each with Jump to Source and Add to board.",
    "workspace.verify_cards": "Mark the selected suggestions as checked by you. Cards you made are verified already.",
    "viewer.data_select": "Drag around a chart or table (PDF, image, video frame, text). "
                          "Then save it as a chart card, approximate its data with a vision model, or both.",
}


def workspace_notes_key_specs(spec_class) -> List:
    return [spec_class(*row) for row in _SPECS]
