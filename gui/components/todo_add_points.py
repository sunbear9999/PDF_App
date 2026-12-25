"""“Add to To-do” in the Citations, Notes, Essay, chat, Workspace and Walkthrough panels.

Each helper attaches the shared gesture (``todo_add.add_to_todo``: click adds with
defaults, Shift+click opens the quick-add dialog) to a panel that already exists, so the
panels themselves change by a line or two:

* **Citations**: after a citation analysis, "☐ Cited works to To-do" adds the source's
  bibliography under Sources to find, skipping works already in the project;
* **Notes**: "☐ Develop this note later" on a note's menu;
* **Essay**: "☐ To-do" in the essay toolbar (the selected passage, or the essay);
* **Research Assistant answers**: "☐ Verify this later" on selected text;
* **Workspace** and **Research Walkthrough**: "Start a research plan" buttons.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List

from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton

from gui.components.artifact_actions import bind_artifact_action
from gui.components.todo_add import add_to_todo
from gui.components.todo_requests import cited_work_request, chat_claim_request, note_request, writing_request
from gui.icons import with_icon

MAX_CITED = 300


def _shift() -> bool:
    from PySide6.QtCore import Qt
    return bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)


def _tip(app_context, action_id: str, fallback: str) -> str:
    from gui.components.action_tooltips import tooltip
    return tooltip(app_context, action_id, fallback)


def _available(app_context) -> bool:
    return getattr(app_context, "todo_service", None) is not None


class _Holder:
    """``bind_artifact_action`` keeps a weak method; this keeps a plain function alive with its owner."""

    def __init__(self, callback) -> None:
        self.callback = callback

    def run(self) -> None:
        self.callback()


def _bind(app_context, owner, identity: str, label: str, callback, mount: str, widget) -> None:
    holder = _Holder(callback)
    owner._todo_holders = getattr(owner, "_todo_holders", []) + [holder]
    bind_artifact_action(app_context, owner, identity, label, holder.run, mount, widget)


# ------------------------------------------------------------------ citations
def cited_work_requests(index: Any, doc_path: str) -> List[Dict[str, Any]]:
    name = os.path.basename(doc_path or "") or "this source"
    out = []
    for entry in list(getattr(index, "bibliography_entries", None) or [])[:MAX_CITED]:
        request = cited_work_request(entry, name)
        request["link"]["path"] = doc_path               # the citing source (For this source)
        out.append(request)
    return out


def add_cited_works(app_context, index: Any, doc_path: str) -> bool:
    """Every work the source cites → Sources to find, except works already in the project."""
    from gui.components.todo_commands import shared_commands
    requests = cited_work_requests(index, doc_path)
    if not requests or not _available(app_context):
        return False

    def done(result: Any) -> None:
        from core.services.notifications import NotificationAction
        from gui.components.todo_add import UNDO
        result = result or {}
        parts = [f"{result.get('in_project', 0)} already in your project"] if result.get("in_project") else []
        if result.get("skipped"):
            parts.append(f"{result['skipped']} already on your list")
        token = result.get("undo_token") or ""
        service = getattr(app_context, "notification_service", None)
        if service is not None:
            service.notify(f"Added {result.get('added', 0)} cited works under Sources to find"
                           + (f" ({', '.join(parts)})." if parts else "."), "success", key="todo.cited_works",
                           action=NotificationAction("Undo", UNDO, {"token": token}) if token else None)
    origin = {"action": "citations", "label": f"From the bibliography of {os.path.basename(doc_path or '')}"}
    return shared_commands(app_context).write("import_missing_works", done, requests=requests, origin=origin)


# ---------------------------------------------------------------------- notes
def add_note_action(menu: QMenu, app_context, bubble) -> None:
    """The Notes list's "☐ Develop this note later" entry (``NoteBubble`` context menu)."""
    if not _available(app_context):
        return
    subject = (getattr(getattr(bubble, "lbl_subj", None), "text", lambda: "")() or "").strip().strip('"')
    page = getattr(bubble, "page_num", None) if getattr(bubble, "source_type", "pdf") == "pdf" else None
    request = note_request(getattr(bubble, "annot_id", ""), subject, getattr(bubble, "_legacy_body", "") or "",
                           getattr(bubble, "pdf_path", "") or "", page if isinstance(page, int) else None,
                           os.path.basename(getattr(bubble, "pdf_path", "") or ""))
    action = with_icon(menu.addAction("Develop this note later (To-do)"), "todo")
    action.setToolTip(_tip(app_context, "notes.note_todo", "Add this note to the To-do list under Notes to develop."))
    action.triggered.connect(lambda: add_to_todo(app_context, request, interactive=_shift(), parent=bubble))


# ----------------------------------------------------------------------- chat
def add_chat_claim_action(menu: QMenu, app_context, text: str, parent=None) -> None:
    """Selected text in a Research Assistant answer → Claims to verify."""
    if not _available(app_context) or not str(text or "").strip():
        return
    action = with_icon(menu.addAction("Verify this later (To-do)"), "todo")
    action.setToolTip(_tip(app_context, "research.claim_todo", "Add this sentence to the To-do list under Claims to verify."))
    action.triggered.connect(lambda: add_to_todo(app_context, chat_claim_request(text), interactive=_shift(), parent=parent))


# ---------------------------------------------------------------------- essay
def attach_essay_todo(tab, app_context) -> None:
    """A "☐ To-do" button in the essay toolbar: the selected passage, or the essay as a whole."""
    layout = getattr(tab, "top_layout", None)
    if layout is None or not _available(app_context):
        return
    button = with_icon(QPushButton("To-do", tab), "todo")
    button.setToolTip(_tip(app_context, "essay.todo", "Add the selected passage (or this essay) to the To-do list."))

    def add() -> None:
        view = getattr(tab, "web_view", None)
        selection = view.selectedText() if view is not None else ""
        title = tab.title_input.text() if hasattr(tab, "title_input") else ""
        add_to_todo(app_context, writing_request(str(getattr(tab, "current_essay_id", "")), title, selection),
                    interactive=_shift(), parent=tab)
    button.clicked.connect(lambda _=False: add())
    layout.insertWidget(max(0, layout.count() - 1), button)
    tab.todo_button = button
    _bind(app_context, tab, "essay.todo", "Add Essay Passage to To-do", add, "toolbar:essay", button)


# --------------------------------------------------------------- start a plan
def plan_button(app_context, parent, text: str = "Plan", template_id: str = "", identity: str = "",
                mount: str = "toolbar:workspace", icon: str = "mapping") -> QPushButton:
    """A "Start a research plan" button; with ``identity`` it is also a bound, re-keyable action."""
    from gui.components.todo_plan_dialog import open_start_plan
    button = with_icon(QPushButton(text, parent), icon)
    button.setToolTip(_tip(app_context, identity or "todo.start_plan",
                           "Start a research plan in the To-do list: steps with sub-steps, buttons that run them and Show me."))
    start = lambda: open_start_plan(app_context, parent, template_id)  # noqa: E731
    button.clicked.connect(lambda _=False: start())
    if identity:
        _bind(app_context, parent, identity, text.rstrip("…"), start, mount, button)
    return button


def attach_walkthrough_plan(panel, app_context) -> None:
    """A bar at the top of the Research Walkthrough: turn the walkthrough into a To-do plan."""
    from core.services.todo.builtin_templates import WALKTHROUGH_ID
    layout = panel.layout() if panel is not None else None
    if layout is None or getattr(app_context, "todo_template_service", None) is None:
        return
    bar = QFrame(panel)
    row = QHBoxLayout(bar)
    row.setContentsMargins(0, 0, 0, 0)
    label = QLabel("Want the steps as a checklist? Every step and its sub-steps go to your To-do list, "
                   "with the same Show me guides.", bar)
    label.setWordWrap(True)
    button = plan_button(app_context, bar, "Make this my To-do plan…", WALKTHROUGH_ID, "walkthrough.make_plan",
                         "toolbar:walkthrough", icon="todo")
    row.addWidget(label, 1)
    row.addWidget(button)
    layout.insertWidget(0, bar)
    panel.todo_plan_bar = bar


__all__ = ["add_chat_claim_action", "add_cited_works", "add_note_action", "attach_essay_todo",
           "attach_walkthrough_plan", "cited_work_requests", "plan_button"]
