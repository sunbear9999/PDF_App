"""Built-in starter plans for the To-do list.

* **Research walkthrough plan** is built from the Guided Research Walkthrough file
  (``core/help/content/walkthroughs/research_walkthrough.yaml``) each time it is used: one item per
  walkthrough step, its checklist as sub-steps, and the step's "Show me" guides. Editing
  the walkthrough updates the plan; nothing here repeats its wording.
* **Question → sources → argument** is a shorter plan whose steps carry ▶ buttons that open
  the right dock or Intelligence view, and "Show me" guides from the walkthrough.

Registered in ``TodoRegistry`` by ``register_builtin_templates``; plugins add theirs the
same way through ``api.todo.register_template``.
"""
from __future__ import annotations

from typing import Any, Dict, List

from core.registries.todo_registry import TodoRegistry, TodoTemplateSpec

WALKTHROUGH_ID = "builtin.walkthrough"
QUESTION_ID = "builtin.question_sources_argument"
BLANKS = [{"key": "question", "label": "Your research question",
           "placeholder": "e.g. Does ranked-choice voting change turnout?"},
          {"key": "terms", "label": "Starter concepts (comma separated)",
           "placeholder": "e.g. ranked-choice voting, turnout, ballot exhaustion"}]
MAX_STEP_NOTE = 600


def walkthrough_template() -> Dict[str, Any]:
    from core.help.walkthrough_loader import load_research_walkthrough
    spec = load_research_walkthrough()
    items: List[Dict[str, Any]] = []
    for step in spec.steps:
        note = (step.habit or step.body or "").strip()
        guide: Dict[str, Any] = {"walkthrough_step": step.id}
        if step.hooks:
            guide["hooks"] = [hook.id for hook in step.hooks]
        items.append({"title": step.title, "note": note[:MAX_STEP_NOTE], "guide": guide,
                      "children": [{"title": check.label} for check in step.checklist]})
    if not items:
        raise ValueError("The Research Walkthrough could not be read, so its plan is unavailable.")
    return {"id": WALKTHROUGH_ID, "name": "Research walkthrough plan",
            "description": "The Guided Research Walkthrough as a checklist: every step with its sub-steps and "
                           "“Show me” guides. Starter concepts: {terms}",
            "blanks": BLANKS, "root": "Research plan: {question}", "items": items}


def _step(title: str, note: str = "", command: str = "", walkthrough: str = "", children=()) -> Dict[str, Any]:
    node: Dict[str, Any] = {"title": title, "note": note, "children": [dict(c) for c in children]}
    if command:
        node["command"] = command
    if walkthrough:
        node["guide"] = {"walkthrough_step": walkthrough}
    return node


def question_template() -> Dict[str, Any]:
    items = [
        _step("Formulate the research question", "Question: {question}", walkthrough="frame_question", children=(
            _step("Draft the question in one sentence"),
            _step("Narrow it to what your sources can answer"),
            _step("Define the key terms and star them as research focuses (★)", "Concepts: {terms}",
                  "intel:reading_list"))),
        _step("Find sources", walkthrough="search_terms", children=(
            _step("Brainstorm search terms, including opposing angles", command="dock:research",
                  walkthrough="search_terms"),
            _step("Run a Reading List on {terms}", command="intel:reading_list", walkthrough="reading_list"),
            _step("Check the bibliographies of your core sources", command="intel:citations",
                  walkthrough="discover_concepts"))),
        _step("Read and annotate", walkthrough="read_iterate", children=(
            _step("Read the top passages the Reading List suggests", command="intel:reading_list"),
            _step("Highlight claims and write notes in your own words", command="dock:notes"))),
        _step("Map arguments", walkthrough="workspace_map", children=(
            _step("Add claims to the Workspace", command="dock:workspaces"),
            _step("Connect agreements and disagreements", command="dock:workspaces"))),
        _step("Find gaps", walkthrough="hunt_contradictions", children=(
            _step("Claims with one-sided evidence", command="intel:claims"),
            _step("Entities worth investigating", command="intel:entities"))),
        _step("Write", walkthrough="draft_verify", children=(
            _step("Outline the argument", command="dock:essays"),
            _step("Draft each section", command="dock:essays"),
            _step("Check every citation against its page", command="intel:citations"))),
    ]
    return {"id": QUESTION_ID, "name": "Question → sources → argument",
            "description": "A short research plan from question to draft, with buttons that open each tool.",
            "blanks": BLANKS, "root": "Research plan: {question}", "items": items}


def register_builtin_templates(registry: TodoRegistry) -> None:
    registry.register_template(TodoTemplateSpec(
        WALKTHROUGH_ID, "Research walkthrough plan", walkthrough_template, order=10,
        description="Every step of the Guided Research Walkthrough, broken into sub-steps with “Show me” guides."))
    registry.register_template(TodoTemplateSpec(
        QUESTION_ID, "Question → sources → argument", question_template, order=20,
        description="A short plan from question to draft, with buttons that open each tool."))


__all__ = ["QUESTION_ID", "WALKTHROUGH_ID", "question_template", "register_builtin_templates", "walkthrough_template"]
