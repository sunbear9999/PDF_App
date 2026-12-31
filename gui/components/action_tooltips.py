"""Hover descriptions for registered Intelligence commands.

One place says what each button does in plain words. Commands not listed here
fall back to their KeySpec description, so plugin commands get a tooltip too.
The current shortcut, when one is bound, is appended.
"""
from __future__ import annotations

from typing import Dict

TIPS: Dict[str, str] = {
    # Artifact inspector
    "intelligence.save": "Save your edits to this record. The original quote and method are kept; Undo restores the previous version.",
    "intelligence.verify": "Mark this record as checked and correct. Verified records survive reprocessing.",
    "intelligence.reject_artifact": "Mark this record as wrong. It is hidden from views and never re-proposed; Undo restores it.",
    "intelligence.undo": "Undo your last review of this record.",
    "intelligence.reset": "Discard unsaved edits in this form.",
    "intelligence.show_guide": "Open the guide explaining every field shown here.",
    "intelligence.show_provenance": "Fix where this record points in the source, when its recorded location is wrong.",
    "intelligence.show_raw": "Show or hide the record's raw stored data (advanced).",
    "intelligence.help_focused": "Explain the field that has keyboard focus.",
    "intelligence.jump_to_source": "Open the source at this record's exact passage and highlight it.",
    "intelligence.expand_inspector": "Open the selected record in a larger, resizable window.",
    "intelligence.open_doi": "Open the selected bibliography entry's DOI in your browser (needs the internet).",
    "intelligence.browse_occurrences": "List every mention of this entity, or every reference to this bibliography entry, page by page.",
    # Entities
    "intelligence.entity_review": "Review how this entity's mentions are grouped: merge, keep separate or split.",
    "intelligence.entity_merge": "Merge the selected entities into the first one selected: their mentions and spellings move to it. Each merge can be undone.",
    "intelligence.entity_never_merge": "Record that the two selected entities are different, so they are never merged automatically.",
    "intelligence.entity_subgroup": "Put the selected entities under a broader one (e.g. Yucatec Maya under Maya). Each stays its own entity with its own mentions; the broader one lists them.",
    "intelligence.entity_split": "Move the selected mentions out of this entity into a new one you name.",
    "intelligence.entity_research_focus": "Star the selected entities as research focuses (★), or unstar them. Their types stay as they are; "
                                          "focuses can be listed first, filtered, and loaded into the Reading list.",
    "intelligence.entity_aliases": "Other wordings that mean the selected entity (e.g. “sickness” for “disease”). "
                                   "Every place one is written becomes a mention of the entity; sources are reprocessed.",
    "viewer.selection_research_focus": "Star the selected entity as a research focus, or save the selected words as a research concept.",
    # Reading list
    "intelligence.reading_list.run": "Find the shortest page ranges that cover your concepts, the matches for each concept, "
                                     "and cited sources worth adding. Local; uses meaning matches when the embedding model is set up.",
    "intelligence.reading_list.save": "Keep this Reading list (concepts, filters and results) in the project to open later.",
    "intelligence.reading_list.open": "Open a saved Reading list; it says when the project changed since it was saved.",
    "intelligence.reading_list.add_concept": "Add a concept box. Unticked: match entities. Ticked (General): match any passage by meaning.",
    "intelligence.reading_list.load_focuses": "Fill the concept boxes with your research focuses (★).",
    "intelligence.reading_list.cancel": "Stop building the Reading list; nothing is saved.",
    "intelligence.reading_list.clear": "Clear the concept boxes and results. Saved Reading lists are kept.",
    "intelligence.reading_list.add_to_find": "Add this work to your To-do list under Sources to find. "
                                             "A work already listed there is not added twice.",
    "notes.scratchpad_new": "Start a new, blank scratchpad here. Every scratchpad is saved with the project.",
    "notes.scratchpad_delete": "Delete the scratchpad shown here from the project (after you confirm).",
    # Review queue
    "intelligence.review_issues": "Work through items the system is unsure about, one at a time.",
    "intelligence.review_save_next": "Save your decision on this item and show the next one.",
    "intelligence.review_skip": "Leave this item for now; it comes back when you revisit skipped items.",
    "intelligence.review_defer": "Put this item aside for later without deciding.",
    "intelligence.review_undo": "Undo your last decision in this queue.",
    "intelligence.review_jump": "Open the source at this item's passage.",
    "intelligence.review_reset_queue": "Show items you skipped earlier again.",
    # Connection and grouping decisions
    "intelligence.decision.confirm": "Accept this proposal: the link or grouping becomes confirmed. Undo reverses it.",
    "intelligence.decision.reject": "Reject this proposal: it is hidden and not proposed again. Undo reverses it.",
    "intelligence.decision.undo": "Undo the decision you just saved.",
    "intelligence.decision.reload": "Reload both records, in case they changed elsewhere.",
    "intelligence.decision.discard": "Discard the choices you made here without saving.",
    "intelligence.decision.jump_source": "Open the source at a passage that mentions the first item.",
    "intelligence.decision.jump_target": "Open the source at a passage that mentions the second item.",
    "intelligence.decision.jump_evidence": "Open the source at the sentence this link is based on.",
    "intelligence.decision.guide": "Explain what each decision does.",
    # Connections
    "intelligence.review_connections": "Go through connections between entities one sentence at a time. Filter by kind of connection or entity type.",
    "intelligence.connection.save": "Save this as a confirmed connection of the chosen type. Undo reverses it.",
    "intelligence.connection.reject": "Reject this connection: the sentence does not connect them. Undo reverses it.",
    "intelligence.connection.skip": "Leave this one for now and show the next connection.",
    "intelligence.connection.undo": "Undo your last save or reject.",
    "intelligence.connection.jump": "Open the source at this sentence.",
    # Dock toolbar
    "intelligence.refresh": "Reload this tab from the project.",
    "intelligence.backfill": "Run every processing stage that has not finished for the chosen sources.",
    "intelligence.processing": "See and control processing stages for each source.",
    "intelligence.follow_reading": "Follow reading: the scope switches to the source you open. Choosing a scope yourself pins it.",
    "intelligence.toggle_page_panel": "Switch to the “On this page” tab: the names, citations and notes on the page you are reading.",
    "intelligence.previous_page": "Show the previous page of results.",
    "intelligence.next_page": "Show the next page of results.",
    # Guided Research Walkthrough
    "app.walkthrough_toggle": "Open the Guided Walkthroughs where you left off: learn Papyrus step by step in your own project.",
    "app.walkthrough_show_where": "Dim the background and spotlight the exact control for this step. Click Got it or Escape anytime.",
    "app.walkthrough_next": "Move to the next step of the walkthrough.",
    "app.walkthrough_prev": "Go back to the previous step of the walkthrough.",
}

from gui.managers.todo_key_specs import TIPS as _TODO_TIPS  # noqa: E402
TIPS.update(_TODO_TIPS)
from gui.managers.workspace_notes_key_specs import TIPS as _WORKSPACE_NOTES_TIPS  # noqa: E402
TIPS.update(_WORKSPACE_NOTES_TIPS)
from gui.managers.methodology_key_specs import TIPS as _METHODOLOGY_TIPS  # noqa: E402
TIPS.update(_METHODOLOGY_TIPS)


def tooltip(ctx, identity: str, label: str = "") -> str:
    keys = getattr(ctx, "keybinding_registry", None)
    spec = keys.get_spec(identity) if keys is not None and hasattr(keys, "get_spec") else None
    text = TIPS.get(identity) or (spec.description if spec and spec.description and spec.description != label else "")
    text = text or label
    shortcut = keys.get_effective_key(identity) if spec is not None else ""
    return f"{text} ({shortcut})" if shortcut else text
