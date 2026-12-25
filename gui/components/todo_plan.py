"""Plan steps in the To-do list: their ▶ command buttons and "Show me" guides.

A to-do from a template or a notice carries ``command`` (what its ▶ button runs) and a
``plan_step`` widget whose ``guide`` says what "Show me" highlights. Commands:

* ``dock:<dock id>``: open a dock (``dock:workspaces``);
* ``intel:<view id>``: open the Intelligence dock on a view (``intel:reading_list``);
* ``notify:<action id>``: run a registered notification action with ``link['args']``
  (``notify:intelligence.reindex_sources``);
* anything a plugin registered with ``register_command(prefix, run, label)``.

"Show me" reuses the Guided Research Walkthrough's own guides (its YAML steps and hooks)
through the help system's tutorial engine: it only highlights, it never clicks for you,
and nothing in the help module changes.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

from gui.components.flow_layout import FlowLayout
from gui.components.todo_widgets import _button, _frame, _label, register_widget
from gui.icons import with_icon

Runner = Callable[[Any, str, Dict[str, Any]], bool]
_COMMANDS: Dict[str, Tuple[Runner, Callable[[str], str]]] = {}
DOCK_LABELS = {"research": "Research Assistant", "workspaces": "Workspace", "notes": "Notes", "essays": "Essay Writer",
               "citations": "Citations", "intelligence": "Intelligence", "scratchpads": "Scratchpad",
               "walkthrough": "Research Walkthrough", "todo": "To-do"}
VIEW_LABELS = {"reading_list": "Reading list", "entities": "People & Places", "claims": "Claims & Evidence",
               "citations": "Citations", "overview": "Overview", "timeline": "Timeline", "artifacts": "Explore",
               "on_this_page": "On this page", "notes": "Notes", "graph": "Graph"}
ACTION_LABELS = {"intelligence.reindex_sources": "Index now", "ocr.show_prompt": "Open the OCR prompt"}
MAX_GUIDE_BUTTONS = 4


# ------------------------------------------------------------------ commands
def register_command(prefix: str, run: Runner, label: Optional[Callable[[str], str]] = None) -> None:
    """``run(app_context, argument, item) -> bool`` for commands ``"<prefix>:<argument>"``."""
    _COMMANDS[prefix] = (run, label or (lambda argument: f"Run {argument}"))


def unregister_command(prefix: str) -> None:
    _COMMANDS.pop(prefix, None)


def command_label(command: str) -> str:
    prefix, _sep, argument = str(command or "").partition(":")
    entry = _COMMANDS.get(prefix)
    return entry[1](argument) if entry else "Run"


def run_command(app_context, command: str, item: Optional[Dict[str, Any]] = None) -> bool:
    prefix, _sep, argument = str(command or "").partition(":")
    entry = _COMMANDS.get(prefix)
    if entry is None:
        _notice(app_context, f"This step's button needs something that is not available ({prefix or 'no command'}).")
        return False
    return bool(entry[0](app_context, argument, item or {}))


def _notice(app_context, message: str) -> None:
    service = getattr(app_context, "notification_service", None)
    if service is not None:
        service.notify(message, "info", key="todo.plan.unavailable", cooldown=2)


def _open_dock(app_context, dock_id: str, _item=None):
    manager = getattr(app_context, "dock_manager", None)
    return manager.spawn(dock_id) if manager is not None and dock_id else None


def _open_view(app_context, view_id: str, _item=None):
    dock = _open_dock(app_context, "intelligence")
    widget = dock.widget() if dock is not None else None
    if widget is None or not hasattr(widget, "show_view"):
        return None
    widget.show_view(view_id)
    ensure = getattr(widget, "_ensure_current_panel", None)
    if callable(ensure):
        ensure()
    return widget


def _run_action(app_context, action_id: str, item: Dict[str, Any]) -> bool:
    from core.services.notifications import NotificationAction
    service = getattr(app_context, "notification_service", None)
    if service is None:
        return False
    args = dict((item.get("link") or {}).get("args") or {})
    return bool(service.run_action(NotificationAction(ACTION_LABELS.get(action_id, "Run"), action_id, args)))


register_command("dock", lambda ctx, arg, item: _open_dock(ctx, arg) is not None,
                 lambda arg: f"Open {DOCK_LABELS.get(arg, arg.replace('_', ' ').title())}")
register_command("intel", lambda ctx, arg, item: _open_view(ctx, arg) is not None,
                 lambda arg: f"Open {VIEW_LABELS.get(arg, arg.replace('_', ' ').title())}")
register_command("notify", _run_action, lambda arg: ACTION_LABELS.get(arg, "Run"))


def run_reading_list(app_context, term: str) -> bool:
    """Open the Reading list with ``term`` as its only concept and build it (concept to-dos)."""
    widget = _open_view(app_context, "reading_list")
    if widget is None:
        return False
    from gui.components.reading_list.panel import ReadingListPanel
    panels = widget.findChildren(ReadingListPanel)
    if not panels:
        return False
    panels[0].boxes.set_terms([{"text": term}])
    panels[0].run()
    return True


# ------------------------------------------------------------------- show me
def _walkthrough(app_context):
    spec = getattr(getattr(app_context, "help_service", None), "walkthrough_spec", None)
    if spec is None:
        from core.help.walkthrough_loader import load_research_walkthrough
        spec = load_research_walkthrough()
    return spec


def guide_steps(app_context, guide: Dict[str, Any], hook_id: str = "") -> List[Any]:
    """Tutorial steps for a guide: a walkthrough step's hook (as its own "Show me" builds them),
    the step's anchor, or a plain ``target_id`` / ``text`` pair from a plugin template."""
    from core.help.models import TutorialStep
    if guide.get("target_id"):
        return [TutorialStep(id=f"todo.guide.{guide['target_id']}", target_id=guide["target_id"],
                             text=guide.get("text") or "Here.")]
    step = next((s for s in _walkthrough(app_context).steps if s.id == guide.get("walkthrough_step")), None)
    if step is None:
        return []
    hooks = [h for h in step.hooks if not hook_id or h.id == hook_id]
    if hooks:
        hook = hooks[0]
        base = f"walkthrough.{step.id}.{hook.id}"
        steps = [TutorialStep(id=base, target_id=hook.target_id, text=hook.spotlight_text or f"**{step.title}**\n\n{hook.label}",
                              before_actions=list(hook.before_actions), advance_condition=hook.advance)]
        return steps + [TutorialStep(id=f"{base}.then{n}", target_id=f.target_id, text=f.text, advance_condition=f.advance)
                        for n, f in enumerate(hook.then)]
    if step.target_id:
        return [TutorialStep(id=f"walkthrough.{step.id}", target_id=step.target_id,
                             text=f"**{step.title}**\n\n{step.habit or step.body[:220]}",
                             before_actions=list(step.before_actions))]
    return []


def show_me(app_context, guide: Dict[str, Any], hook_id: str = "") -> bool:
    engine = getattr(getattr(app_context, "help_service", None), "tutorial_engine", None)
    steps = guide_steps(app_context, guide, hook_id)
    if engine is None or not steps:
        _notice(app_context, "There is nothing to highlight for this step.")
        return False
    return bool(engine.start_steps(steps, title=_walkthrough(app_context).title, tutorial_id=f"_guide.{steps[0].id}"))


def guide_buttons(app_context, guide: Dict[str, Any]) -> List[Tuple[str, str]]:
    """(label, hook id) pairs for a guide's "Show me" buttons; AI-only hooks hide when AI is off."""
    if guide.get("target_id"):
        return [("Show me", "")]
    step = next((s for s in _walkthrough(app_context).steps if s.id == guide.get("walkthrough_step")), None)
    if step is None:
        return []
    ai_on = bool(getattr(getattr(app_context, "llm_manager", None), "ai_enabled", False))
    wanted = guide.get("hooks") or [h.id for h in step.hooks]
    hooks = [h for h in step.hooks if h.id in wanted and (ai_on or not h.ai_only)]
    if not hooks:
        return [("Show me", "")] if step.target_id else []
    return [(h.label, h.id) for h in hooks[:MAX_GUIDE_BUTTONS]]


# -------------------------------------------------------------------- widgets
def plan_step_widget(app_context, item, parent):
    spec = item.get("widget") or {}
    frame, layout = _frame(parent)
    row = FlowLayout()
    if item.get("command"):
        row.addWidget(with_icon(_button(command_label(item["command"]), "Do this step now.", frame,
                                        lambda: run_command(app_context, item["command"], item)), "play"))
    guide = spec.get("guide") or {}
    for label, hook_id in guide_buttons(app_context, guide) if guide else []:
        row.addWidget(with_icon(_button(label, "Highlight where to do this, without doing it for you.", frame,
                                        lambda h=hook_id: show_me(app_context, guide, h)), "eye"))
    layout.addLayout(row)
    frame.setAccessibleName("Plan step")
    return frame


def concept_chip(app_context, item, parent):
    spec = item.get("widget") or {}
    term = str(spec.get("term") or (item.get("link") or {}).get("term") or "")
    frame, layout = _frame(parent)
    layout.addWidget(with_icon(_label(term, frame, bold=True), "focus"))
    layout.addWidget(with_icon(_button("Run Reading List", "Open the Reading list with this concept and build it.", frame,
                                       lambda: run_reading_list(app_context, term)), "play"))
    frame.setAccessibleName("Concept")
    return frame


register_widget("plan_step", plan_step_widget)
register_widget("concept_chip", concept_chip)

__all__ = ["command_label", "guide_buttons", "guide_steps", "register_command", "run_command", "run_reading_list",
           "show_me", "unregister_command"]
