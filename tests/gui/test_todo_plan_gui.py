"""To-do plans in the GUI: starting a plan, ▶ and Show me buttons, the empty-list prompt, the walkthrough bar,
saving a template, and the Citations / Notes / Essay / chat / concept / OCR add points."""
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QMainWindow, QMenu, QPushButton, QVBoxLayout, QWidget

from core.registries.todo_registry import TodoRegistry
from core.registries.todo_builtins import register_builtins
from core.services.notifications import NotificationService
from core.services.todo import TodoService
from core.services.todo.builtin_templates import QUESTION_ID, WALKTHROUGH_ID
from core.services.todo.template_service import TodoTemplateService
from gui.components import todo_plan
from gui.components.todo_add import install_todo_actions
from gui.docks.todo.todo_dock import TodoWidget
from tests.services.intelligence.vector_fakes import Project


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


class Bus(QObject):
    todo_changed = Signal(object, object)
    source_switched = Signal(object, object)
    project_loaded = Signal(object, object)
    project_clearing_started = Signal(object, object)
    notification_requested = Signal(object)
    intelligence_action_requested = Signal(object, object)
    document_action_requested = Signal(object, object)
    ocr_status_updated = Signal(object, object)
    theme_changed = Signal(object, object)
    intelligence_state_changed = Signal(object, object)
    ocr_action_requested = Signal(object, object)
    help_action_requested = Signal(object, object)


def _wait(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while not predicate() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return predicate()


class Engine:
    def __init__(self):
        self.started = []

    def start_steps(self, steps, title="", tutorial_id=""):
        self.started.append((steps, tutorial_id))
        return True


@pytest.fixture
def dock(app, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    pm = Project()
    pm._conn.execute("PRAGMA foreign_keys = ON")
    bus = Bus()
    notes = NotificationService(bus, persist=False)
    notes.presenter_ready()
    registry = TodoRegistry()
    register_builtins(registry)
    todo = TodoService(pm, bus, registry=registry)
    from core.help.walkthrough_loader import load_research_walkthrough
    engine = Engine()
    ctx = SimpleNamespace(todo_service=todo, notification_service=notes, bus=bus,
                          todo_template_service=TodoTemplateService(todo, str(tmp_path / "templates"), registry),
                          help_service=SimpleNamespace(tutorial_engine=engine, walkthrough_spec=load_research_walkthrough()),
                          llm_manager=SimpleNamespace(ai_enabled=False))
    install_todo_actions(ctx)
    window = QMainWindow()
    widget = TodoWidget(ctx, window)
    window.setCentralWidget(widget)
    ctx.dock_manager = SimpleNamespace(spawn=lambda _id: SimpleNamespace(widget=lambda: widget))
    window.show()
    assert _wait(lambda: widget.list_id)
    yield SimpleNamespace(widget=widget, ctx=ctx, window=window, service=todo, engine=engine)
    widget.shutdown()
    window.close()


def _host_buttons(detail):
    out = []
    for i in range(detail.widget_host.count()):
        frame = detail.widget_host.itemAt(i).widget()
        out += [b.text() for b in frame.findChildren(QPushButton)]
    return out


def test_an_empty_list_offers_a_plan_and_the_walkthrough_plan_is_broken_into_steps(dock):
    from gui.components.todo_plan_dialog import StartPlanDialog
    assert _wait(lambda: dock.widget.empty.isVisible())
    dialog = StartPlanDialog(dock.ctx, dock.window, WALKTHROUGH_ID)
    assert _wait(lambda: dialog.list.count() >= 2), dialog.status.text()
    assert dialog.current()["id"] == WALKTHROUGH_ID
    assert set(dialog.blank_edits) == {"question", "terms"}
    assert dialog.preview.topLevelItem(0).text(0) == "Research plan: {question}"
    dialog.blank_edits["question"].setText("Does RCV change turnout?")
    dialog.apply()
    assert _wait(lambda: not dialog.isVisible())
    assert _wait(lambda: any(i["title"] == "Research plan: Does RCV change turnout?"
                             for i in dock.widget.tree.get("items", [])))
    assert _wait(lambda: not dock.widget.empty.isVisible())
    items = dock.widget.tree["items"]
    root = next(i for i in items if i["parent_id"] is None)
    steps = [i for i in items if i["parent_id"] == root["item_id"]]
    framing = next(s for s in steps if s["widget"].get("guide", {}).get("walkthrough_step") == "frame_question")
    assert [i["title"] for i in items if i["parent_id"] == framing["item_id"]][:1] == [
        "Create or open a .pdfproj project."]
    dock.widget.reveal(dock.widget.list_id, framing["item_id"])
    assert _wait(lambda: "Show me: Project menu" in _host_buttons(dock.widget.detail))
    button = next(b for b in dock.widget.detail.findChildren(QPushButton) if b.text() == "Show me: Project menu")
    button.click()
    steps, tutorial_id = dock.engine.started[-1]
    assert steps[0].target_id == "toolbar.project_btn" and tutorial_id.startswith("_guide.walkthrough.frame_question")


def test_plan_step_buttons_run_their_commands(dock, monkeypatch):
    opened, actions = [], []
    dock.ctx.dock_manager = SimpleNamespace(spawn=lambda dock_id: opened.append(dock_id) or None)
    monkeypatch.setattr(dock.ctx.notification_service, "run_action", lambda action: actions.append(action) or True)
    item = {"command": "dock:workspaces", "widget": {"type": "plan_step", "guide": {}}}
    frame = todo_plan.plan_step_widget(dock.ctx, item, dock.window)
    [button] = frame.findChildren(QPushButton)
    assert button.text() == "Open Workspace"
    button.click()
    assert opened == ["workspaces"]
    index = {"command": "notify:intelligence.reindex_sources", "link": {"args": {"source_ids": ["s1"]}}}
    assert todo_plan.command_label(index["command"]) == "Index now"
    todo_plan.run_command(dock.ctx, index["command"], index)
    assert actions[-1].payload == {"source_ids": ["s1"]}
    assert not todo_plan.run_command(dock.ctx, "unknown:thing", {})
    todo_plan.register_command("zotero", lambda ctx, arg, item: opened.append(f"z:{arg}") or True, lambda a: "Sync")
    try:
        assert todo_plan.command_label("zotero:lib") == "Sync" and todo_plan.run_command(dock.ctx, "zotero:lib")
    finally:
        todo_plan.unregister_command("zotero")
    assert opened[-1] == "z:lib"


def test_saving_selected_todos_as_a_template_previews_what_is_dropped(dock):
    from gui.components.todo_plan_dialog import SaveTemplateDialog
    parent = dock.service.add({"title": "Chapter 3", "steps": ["Find agreeing"]})
    dock.service.add({"title": "Investigate Jane", "kind": "entity", "link": {"ref": "entity:e1", "artifact_id": "e1"},
                      "parent_id": parent["item_id"]})
    dialog = SaveTemplateDialog(dock.ctx, [parent["item_id"]], "", dock.window)
    assert _wait(lambda: dialog.save_button.isEnabled()), dialog.status.text()
    assert "“Investigate Jane”: its link (entity)" in dialog.status.text()
    assert dialog.name.text() == "Chapter 3"
    dialog.save()
    assert _wait(lambda: any(t["name"] == "Chapter 3" and t["origin"] == "user"
                             for t in dock.ctx.todo_template_service.templates()))


def test_walkthrough_bar_and_workspace_button_open_the_plan_dialog(dock, monkeypatch):
    from gui.components import todo_add_points, todo_plan_dialog
    opened = []
    monkeypatch.setattr(todo_plan_dialog, "open_start_plan", lambda ctx, parent=None, template_id="": opened.append(template_id))
    panel = QWidget(dock.window)
    QVBoxLayout(panel).addWidget(QPushButton("existing", panel))
    todo_add_points.attach_walkthrough_plan(panel, dock.ctx)
    assert panel.layout().itemAt(0).widget() is panel.todo_plan_bar
    [button] = [b for b in panel.todo_plan_bar.findChildren(QPushButton)]
    button.click()
    workspace = todo_add_points.plan_button(dock.ctx, panel, "Plan", identity="workspace.start_plan")
    workspace.click()
    assert opened == [WALKTHROUGH_ID, ""]


def test_add_points_in_citations_notes_essay_chat_and_concepts(dock):
    from gui.components import todo_add_points
    from gui.components.reading_list.concept_boxes import ConceptBoxes
    from core.models.extraction_models import BibliographyEntry
    dock.service.project_manager.sources.append({"id": "s2", "title": "Already imported work about ballots"})
    index = SimpleNamespace(bibliography_entries=[
        BibliographyEntry("b1", "d", "Smith, J. (2019). Ranked ballots.", ["Smith"], year="2019", title="Ranked ballots"),
        BibliographyEntry("b2", "d", "Doe (2020). Already imported work about ballots.", ["Doe"], year="2020",
                          title="Already imported work about ballots")])
    assert todo_add_points.add_cited_works(dock.ctx, index, "/books/a.pdf")
    assert _wait(lambda: any(i["title"] == "Find: Smith (2019). Ranked ballots" for i in dock.widget.tree.get("items", [])))
    assert not any("Already imported" in i["title"] for i in dock.widget.tree["items"])

    menu = QMenu(dock.window)
    bubble = SimpleNamespace(annot_id=7, lbl_subj=SimpleNamespace(text=lambda: '"turnout rose"'), _legacy_body="check",
                             pdf_path="/books/a.pdf", page_num=4, source_type="pdf")
    todo_add_points.add_note_action(menu, dock.ctx, bubble)
    todo_add_points.add_chat_claim_action(menu, dock.ctx, "RCV raised turnout by 10%.", dock.window)
    labels = [a.text() for a in menu.actions()]
    assert labels == ["Develop this note later (To-do)", "Verify this later (To-do)"]
    for action in menu.actions():
        action.trigger()
    assert _wait(lambda: {"Develop note: “check”", "Verify: “RCV raised turnout by 10%.”"}
                 <= {i["title"] for i in dock.widget.tree.get("items", [])})

    tab = QWidget(dock.window)
    tab.top_layout = QHBoxLayout(tab)
    tab.top_layout.addWidget(QPushButton("Export PDF", tab))
    tab.title_input, tab.current_essay_id = QLineEdit("Chapter draft", tab), "essay-1"
    tab.web_view = SimpleNamespace(selectedText=lambda: "")
    todo_add_points.attach_essay_todo(tab, dock.ctx)
    tab.todo_button.click()
    assert _wait(lambda: any(i["title"] == "Work on “Chapter draft”" for i in dock.widget.tree.get("items", [])))

    boxes = ConceptBoxes(dock.window)
    sent = []
    boxes.todo_requested.connect(sent.append)
    boxes.rows[0].text.setText("voter turnout")
    boxes.rows[0].todo.click()
    assert sent == ["voter turnout"]


def test_the_ocr_prompt_offers_later(dock, monkeypatch):
    from gui.components.dialogs.ocr_required_dialog import OcrRequiredDialog
    dock.ctx.model_dependency_service = SimpleNamespace(status=lambda _id: "ready", list_dependencies=lambda probe=False: [])
    dialog = OcrRequiredDialog(dock.ctx, {"path": "/books/scan.pdf", "source_id": "s9", "stage": "document_parse",
                                          "reason": "needs_ocr"}, dock.window)
    assert dialog.later_button.isVisibleTo(dialog)
    dialog.later()
    assert _wait(lambda: any(i["title"] == "Run OCR on “scan.pdf”" for i in dock.widget.tree.get("items", [])))
    item = next(i for i in dock.widget.tree["items"] if i["title"] == "Run OCR on “scan.pdf”")
    assert item["command"] == "notify:ocr.show_prompt" and item["link"]["ref"] == "stage:document_parse:s9"


def test_question_template_has_tool_buttons(dock):
    template = dock.ctx.todo_template_service.template(QUESTION_ID)
    commands = [c.get("command") for node in template["items"] for c in node["children"] if c.get("command")]
    assert "intel:reading_list" in commands and "dock:workspaces" in commands
    assert all(todo_plan.command_label(c) != "Run" for c in commands)
