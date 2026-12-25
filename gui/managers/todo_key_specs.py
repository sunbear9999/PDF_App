"""KeySpecs and hover descriptions for the To-do dock and the "Add to To-do" gesture.

Appended to ``build_builtin_key_specs()`` and ``action_tooltips.TIPS`` so the To-do
commands stay in one file (keybinding_registry.py is already long).
"""
from __future__ import annotations

from typing import Dict, List

SCOPE = "todo"

# (action_id, label, scope, description, default_key)
_SPECS = (
    ("todo.open_dock", "Open To-do List", "global", "Open the To-do dock.", ""),
    ("todo.add_selection", "Add Selection to To-do", "global",
     "Add whatever is selected in the focused panel to the To-do list.", ""),
    ("todo.new_item", "New To-do", SCOPE, "Add a to-do after the selected one.", ""),
    ("todo.toggle_done", "Tick or Untick To-do", SCOPE, "Mark the selected to-dos done, or back to do.", "Space"),
    ("todo.set_ongoing", "Mark To-do Ongoing", SCOPE, "Mark the selected to-dos as being worked on.", ""),
    ("todo.set_waiting", "Mark To-do Waiting", SCOPE, "Mark the selected to-dos as waiting on something.", ""),
    ("todo.set_dropped", "Drop To-do", SCOPE, "Strike the selected to-dos out but keep them for the record.", ""),
    ("todo.indent", "Indent To-do", SCOPE, "Put the selected to-do under the one above it.", "Tab"),
    ("todo.outdent", "Outdent To-do", SCOPE, "Move the selected to-do out one level.", "Shift+Tab"),
    ("todo.move_up", "Move To-do Up", SCOPE, "Move the selected to-do up among its siblings.", "Alt+Up"),
    ("todo.move_down", "Move To-do Down", SCOPE, "Move the selected to-do down among its siblings.", "Alt+Down"),
    ("todo.delete", "Delete To-do", SCOPE, "Delete the selected to-dos and their sub-steps (Undo brings them back).", "Delete"),
    ("todo.split", "Split To-do into Steps", SCOPE, "Break the selected to-do into sub-steps, one per line.", ""),
    ("todo.paste_steps", "Paste Lines as Steps", SCOPE,
     "Paste several lines under the selected to-do, one sub-step per line.", "Ctrl+V"),
    ("todo.focus", "Focus on To-do", SCOPE, "Show only the selected to-do and its sub-steps.", ""),
    ("todo.unfocus", "Back to Whole List", SCOPE, "Leave focus and show the whole list again.", ""),
    ("todo.open_link", "Open What a To-do Is About", SCOPE,
     "Jump to the source, entity or record the selected to-do links to.", ""),
    ("todo.undo", "Undo To-do Change", SCOPE, "Undo the last change to your to-do lists.", "Ctrl+Z"),
    ("todo.view_outline", "To-do Outline View", SCOPE, "Show the whole list with its groups.", ""),
    ("todo.view_now", "To-do Now View", SCOPE, "Show ongoing, important and due to-dos from every group.", ""),
    ("todo.view_source", "To-dos for This Source", SCOPE, "Show the to-dos linked to the source you are reading.", ""),
    ("todo.new_list", "New To-do List", SCOPE, "Make another to-do list in this project.", ""),
    ("todo.rename_list", "Rename To-do List", SCOPE, "Rename the current to-do list.", ""),
    ("todo.archive_list", "Archive To-do List", SCOPE, "Hide the current list; its items are kept.", ""),
    ("todo.delete_list", "Delete To-do List", SCOPE, "Delete the current list and its items (Undo brings it back).", ""),
    ("todo.new_group", "New To-do Group", SCOPE, "Add a group of your own to the current list.", ""),
    ("todo.copy_markdown", "Copy To-do List as Markdown", SCOPE,
     "Copy the current list as Markdown checkboxes, sub-steps indented.", ""),
    ("todo.import_to_find", "Import the To find Scratchpad", SCOPE,
     "Turn the tick-box lines of the old To find scratchpad into Sources to find (the pad is kept).", ""),
    # Add points elsewhere in the app (each also has a ☐ button or a menu entry)
    ("intelligence.reading_list.add_range", "Add Range to To-do", "intelligence",
     "Add the selected reading range to the To-do list under Passages to read.", ""),
    ("intelligence.entity_todo", "Add Entity to To-do", "intelligence",
     "Add the selected entities to the To-do list under Entities to investigate.", ""),
    ("intelligence.decision.todo", "Decide Merge Later", "intelligence",
     "Put the shown merge on the To-do list under Reviews to decide; it is ticked when you decide.", ""),
    ("viewer.selection_todo", "Add Selection to To-do", "viewer",
     "Add the selected passage to the To-do list under Passages to follow up.", ""),
    ("intelligence.reading_list.add_list", "Add Reading List to To-do", "intelligence",
     "Add the whole Reading list as one to-do, with its ranges and sources as sub-steps.", ""),
    # Phase 4–5: more add points, plans and templates
    ("todo.start_plan", "Start a Research Plan", SCOPE,
     "Add a research plan (the Research Walkthrough or a template) to the To-do list as steps with sub-steps.", ""),
    ("todo.save_template", "Save To-dos as Template", SCOPE,
     "Save the selected to-dos and their sub-steps as a template you can use in any project.", ""),
    ("workspace.start_plan", "Start a Research Plan", "workspace",
     "Add a research plan to the To-do list as steps with sub-steps.", ""),
    ("walkthrough.make_plan", "Make the Walkthrough a To-do Plan", "global",
     "Add every Research Walkthrough step and its sub-steps to the To-do list, with Show me guides.", ""),
    ("essay.todo", "Add Essay Passage to To-do", "writing",
     "Add the selected passage (or the whole essay) to the To-do list under Writing.", ""),
    ("citations.cited_todo", "Cited Works to To-do", "citations",
     "Add the works the analysed source cites to the To-do list under Sources to find.", ""),
    ("ocr.required.later", "Run OCR Later (To-do)", "ocr",
     "Put Run OCR on the To-do list under Housekeeping; it is ticked once the text layer is readable.", ""),
)

TIPS: Dict[str, str] = {
    "todo.toggle_done": "Tick the selected to-do (or untick it). When the last sub-step is ticked you are offered its parent.",
    "todo.set_waiting": "Mark as waiting and say on what (an interlibrary loan, a reply…).",
    "todo.split": "Break this to-do into smaller steps: each line you write becomes a sub-step under it.",
    "todo.focus": "Zoom into this to-do: it becomes the whole page, with a way back.",
    "todo.view_now": "Ongoing, important and overdue to-dos from every group, each with its group shown.",
    "todo.view_source": "The to-dos linked to the source you are reading, from every list.",
    "intelligence.reading_list.add_to_find": "Add this work to your To-do list under Sources to find. "
                                             "Adding it again only adds a new note. Shift+click to choose where.",
    "intelligence.reading_list.add_range": "Add this range to your To-do list under Passages to read; "
                                           "it is offered as done once you open it.",
    "intelligence.reading_list.add_list": "Add the whole list as one to-do under Reading lists, its ranges and sources "
                                          "as sub-steps. Adding it again offers only the new ones.",
    "intelligence.entity_todo": "Add the selected entities to your To-do list under Entities to investigate, each "
                                "with a chip that opens it. Shift+click (one entity) to choose where and add a note.",
    "intelligence.decision.todo": "Not sure yet? Put this pair on your To-do list under Reviews to decide, with "
                                  "Merge and Keep separate buttons. It is ticked when you decide either way.",
    "viewer.selection_todo": "Add the selected passage to your To-do list under Passages to follow up, as a quote "
                             "that jumps back here.",
    "todo.start_plan": "Start from a plan instead of a blank list: pick the Research Walkthrough or a template, "
                       "answer its blanks, and get steps with sub-steps, buttons that open the right tool and Show me guides.",
    "todo.save_template": "Save the selected to-dos as a template for any project. Links to sources and entities "
                          "are left out (the text stays); you see what is dropped before saving.",
    "workspace.start_plan": "Start a research plan in the To-do list: steps with sub-steps, buttons that open "
                            "each tool, and Show me guides.",
    "walkthrough.make_plan": "Turn this walkthrough into a To-do checklist: every step with its sub-steps and the "
                             "same Show me guides. Tick steps off as you go.",
    "essay.todo": "Revise later: add the selected passage (or this essay) to your To-do list under Writing. "
                  "Shift+click to choose where and add a note.",
    "citations.cited_todo": "Add every work this source cites to your To-do list under Sources to find. Works "
                            "already in the project are skipped; each looks done once you import it.",
    "ocr.required.later": "Not now? Put Run OCR on your To-do list under Housekeeping. It is ticked when this source "
                          "has a readable text layer.",
    "notes.note_todo": "Add this note to your To-do list under Notes to develop. Shift+click to choose where.",
    "research.claim_todo": "Add the selected sentence to your To-do list under Claims to verify, as a quote.",
    "intelligence.reading_list.concept_todo": "Add this concept to your To-do list under Concepts to explore, "
                                              "with a button that runs the Reading List on it.",
    "todo.add_selection": "Add the selected thing (entity, passage, card, review…) to your To-do list under its usual group. Shift+click any To-do button to choose the group and add a note.",
}


def todo_key_specs(spec_class) -> List:
    return [spec_class(*row) for row in _SPECS]
