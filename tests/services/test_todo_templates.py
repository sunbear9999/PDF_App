"""To-do templates: validation, blanks, the walkthrough plan, saving part of a list, packs, api.todo, ADD_TODO."""
import io
import json
import zipfile

import pytest

from core.registries.todo_registry import TodoRegistry
from core.services.todo import TodoService, templates as t
from core.services.todo.builtin_templates import WALKTHROUGH_ID
from core.services.todo.template_service import PACK_FILE, TodoTemplateService
from tests.services.intelligence.vector_fakes import Project


class Bus:
    def __init__(self):
        self.events = []
        self.todo_changed = self

    def emit(self, event, payload):
        self.events.append((event, payload))


@pytest.fixture
def services(tmp_path):
    pm = Project()
    pm._conn.execute("PRAGMA foreign_keys = ON")
    registry = TodoRegistry()
    from core.registries.todo_builtins import register_builtins
    register_builtins(registry)                       # kinds, groups and the built-in templates
    todo = TodoService(pm, Bus(), registry=registry)
    return todo, TodoTemplateService(todo, str(tmp_path / "todo_templates"), registry)


def test_validation_rejects_what_cannot_be_applied():
    with pytest.raises(ValueError, match="name"):
        t.validate({"items": [{"title": "x"}]})
    with pytest.raises(ValueError, match="at least one item"):
        t.validate({"name": "Empty", "items": []})
    with pytest.raises(ValueError, match="Blank keys"):
        t.validate({"name": "Bad", "blanks": [{"key": "two words"}], "items": [{"title": "x"}]})
    deep = {"title": "x"}
    for _ in range(t.MAX_DEPTH + 1):
        deep = {"title": "x", "children": [deep]}
    with pytest.raises(ValueError, match="nest"):
        t.validate({"name": "Deep", "items": [deep]})


def test_blanks_fill_titles_and_notes_and_an_unanswered_blank_shows_an_ellipsis():
    template = t.validate({"name": "Plan", "blanks": [{"key": "question"}], "root": "Plan: {question}",
                           "items": [{"title": "Search for {question}", "note": "Keep {other} as written",
                                      "command": "dock:research", "children": [{"title": "Step"}]}]})
    [root] = t.to_requests(template, {"question": "  turnout   and RCV "})
    assert root["title"] == "Plan: turnout and RCV"
    child = root["children"][0]
    assert child["title"] == "Search for turnout and RCV"
    assert child["note"] == "Keep {other} as written"          # only declared blanks are filled
    assert child["widget"] == {"type": "plan_step", "guide": {}} and child["command"] == "dock:research"
    assert t.to_requests(template, {})[0]["title"] == "Plan: …"


def test_the_walkthrough_plan_breaks_every_step_into_its_checklist_with_show_me_guides(services):
    from core.help.walkthrough_loader import load_research_walkthrough
    spec = load_research_walkthrough()
    _todo, templates = services
    template = templates.template(WALKTHROUGH_ID)
    assert [node["title"] for node in template["items"]] == [step.title for step in spec.steps]
    for node, step in zip(template["items"], spec.steps):
        assert [c["title"] for c in node["children"]] == [c.label for c in step.checklist]
        assert node["guide"]["walkthrough_step"] == step.id
        assert node["guide"].get("hooks", []) == [h.id for h in step.hooks]


def test_applying_a_template_adds_one_undoable_tree_to_the_active_list(services):
    todo, templates = services
    result = templates.apply_template(WALKTHROUGH_ID, {"question": "Does RCV change turnout?"})
    tree = todo.tree()
    root = next(i for i in tree["items"] if i["item_id"] == result["item_id"])
    assert root["title"] == "Research plan: Does RCV change turnout?" and root["group_id"] is None
    steps = [i for i in tree["items"] if i["parent_id"] == root["item_id"]]
    assert len(steps) == len(templates.template(WALKTHROUGH_ID)["items"])
    assert steps[1]["widget"]["type"] == "plan_step" and steps[1]["widget"]["guide"]["walkthrough_step"]
    assert root["origin"]["label"] == "From the template “Research walkthrough plan”"
    todo.undo(result["undo_token"])
    assert todo.tree()["items"] == []


def test_saving_part_of_a_list_keeps_structure_and_reports_dropped_links(services):
    todo, templates = services
    parent = todo.add({"title": "Chapter 3 evidence", "steps": ["Find agreeing", "Find disagreeing"]})
    todo.add({"title": "Investigate Jane Doe", "kind": "entity", "link": {"ref": "entity:e1", "artifact_id": "e1"},
              "widget": {"type": "entity_chip"}, "parent_id": parent["item_id"]})
    preview = templates.preview_save([parent["item_id"]])
    assert preview["count"] == 4
    assert {d["title"] for d in preview["dropped"]} == {"Investigate Jane Doe"}
    saved = templates.save_template("Chapter plan", [parent["item_id"]], description="Per chapter")
    listed = {s["id"]: s for s in templates.templates()}
    assert listed[saved["id"]]["origin"] == "user" and listed[WALKTHROUGH_ID]["origin"] == "builtin"
    stored = templates.template(saved["id"])
    assert [c["title"] for c in stored["items"][0]["children"]] == [
        "Find agreeing", "Find disagreeing", "Investigate Jane Doe"]
    assert "link" not in json.dumps(stored)
    with pytest.raises(ValueError, match="cannot be deleted"):
        templates.delete_template(WALKTHROUGH_ID)
    assert templates.delete_template(saved["id"]) and saved["id"] not in {s["id"] for s in templates.templates()}


def test_templates_round_trip_through_a_ppack_and_bad_entries_are_skipped(services, tmp_path):
    _todo, templates = services
    templates.import_template({"name": "Lit review", "items": [{"title": "Search", "children": [{"title": "JSTOR"}]}]})
    handler = templates.pack_handler()
    assert [item.display_name for item in handler.collect()] == ["Lit review"]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        written = handler.write(zf, [])
    assert len(written) == 1
    data = json.loads(zipfile.ZipFile(buffer).read(PACK_FILE))
    data.append({"name": "", "items": []})                        # a broken entry never blocks the rest
    other = TodoTemplateService(_todo, str(tmp_path / "other"), templates.registry)
    patched = io.BytesIO()
    with zipfile.ZipFile(patched, "w") as zf:
        zf.writestr(PACK_FILE, json.dumps(data))
    zf = zipfile.ZipFile(patched)
    [preview] = other.pack_handler().preview(zf, [])
    assert preview.metadata["outline"] == "- Search\n  - JSTOR"
    assert other.pack_handler().apply(zf, [], {written[0]: "Lit review (imported)"}) == 1
    assert [s["name"] for s in other.templates() if s["origin"] == "user"] == ["Lit review (imported)"]


def test_plugins_register_kinds_groups_and_templates_and_unloading_removes_them(services, monkeypatch):
    from core.plugins import todo_api
    todo, templates = services
    monkeypatch.setattr(todo_api, "get_todo_registry", lambda: templates.registry)
    core = type("Core", (), {"todo_service": todo, "bus": None})()
    api = todo_api.TodoPluginApi(core, "zotero")
    api.register_group("zotero_reading", "Zotero reading", icon="Z")
    api.register_kind("zotero_item", "Zotero item", group="zotero_reading", completion="suggest")
    template_id = api.register_template({"name": "Weekly", "items": [{"title": "Sync library"}]})
    assert template_id == "zotero.Weekly" and template_id in {s["id"] for s in templates.templates()}
    result = api.import_items([{"title": "Read: Smith 2019", "kind": "zotero_item", "link": {"ref": "z:1"}}],
                              origin_label="Imported from Zotero")
    item = todo.get_item(result["results"][0]["item_id"])
    assert result["added"] == 1 and item["origin"]["label"] == "Imported from Zotero"
    assert api.resolve_linked("zotero_item", "z:1", "Read in Zotero")["action"] == "suggested"
    api._cleanup()
    assert templates.registry.kind("zotero_item") is None and templates.registry.template(template_id) is None
    assert todo.get_item(item["item_id"])["title"] == "Read: Smith 2019"   # items stay as text


def test_the_add_todo_blueprint_step_adds_items_with_steps_or_a_list(services, monkeypatch):
    from core.engine.steps.todo_step import AddTodoStep
    from core.plugins.plugin_step_protocol import StepContext
    todo, _templates = services
    context = StepContext(project_manager=todo.project_manager, blueprint_id="weekly_review")
    step = AddTodoStep.__new__(AddTodoStep)
    monkeypatch.setattr(AddTodoStep, "build_result",
                        lambda self, value: json.loads(value) if isinstance(value, str) else value, raising=False)
    first = step.execute(context, {"title": "Verify claims", "steps": "Claim A\nClaim B",
                                   "group_key": "claims_to_verify"})
    assert first["added"] == 1
    many = step.execute(context, {"items": json.dumps([{"title": "One"}, {"title": "Two"}])})
    assert many["added"] == 2
    tree = todo.tree()
    group = next(g for g in tree["groups"] if g["group_key"] == "claims_to_verify")
    root = next(i for i in tree["items"] if i["title"] == "Verify claims")
    assert root["group_id"] == group["group_id"] and root["origin"]["blueprint_id"] == "weekly_review"
    assert sorted(i["title"] for i in tree["items"] if i["parent_id"] == root["item_id"]) == ["Claim A", "Claim B"]
    assert step.execute(context, {})["status"] == "failed"
