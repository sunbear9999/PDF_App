"""To-do lists: default list, routing, duplicates, container diffs, statuses, tree edits and undo."""
import pytest

from core.models import todo_models as m
from core.services.todo import TodoService
from core.services.todo.exporting import scratch_lines_to_requests
from tests.services.intelligence.vector_fakes import Project


class Bus:
    def __init__(self):
        self.events = []
        self.todo_changed = self

    def emit(self, event, payload):
        self.events.append((event, payload))


@pytest.fixture
def todo():
    pm = Project()
    pm._conn.execute("PRAGMA foreign_keys = ON")      # the app's connection enforces them
    bus = Bus()
    service = TodoService(pm, bus)
    service.bus_events = bus.events
    return service


def _titles(service, list_id=""):
    return [i["title"] for i in service.tree(list_id)["items"]]


def test_a_project_starts_with_one_research_list_and_routes_by_kind(todo):
    lists = todo.lists()
    assert [l["title"] for l in lists] == ["Research"]
    result = todo.add({"title": "Investigate: Jane Doe (Person)", "kind": "entity", "link": {"ref": "PERSON|jane doe"}})
    assert (result["status"], result["group_title"], result["list_title"]) == ("added", "Entities to investigate", "Research")
    tree = todo.tree()
    assert [g["group_key"] for g in tree["groups"]] == ["entities_to_investigate"]   # created on first use only
    assert tree["groups"][0]["open_count"] == 1


def test_a_linked_thing_is_added_once_and_a_new_note_is_appended(todo):
    first = todo.add({"title": "Find: Smith 2019", "kind": "source_to_find", "link": {"ref": "10.1/abc"}})
    again = todo.add({"title": "Find: Smith 2019", "kind": "source_to_find", "link": {"ref": "10.1/abc"},
                      "note": "cited in Book p.12"})
    assert again["status"] == m.NOTE_APPENDED and again["item_id"] == first["item_id"]
    once_more = todo.add({"title": "x", "kind": "source_to_find", "link": {"ref": "10.1/abc"}, "note": "cited in Book p.12"})
    assert once_more["status"] == m.DUPLICATE
    assert todo.get_item(first["item_id"])["note"] == "cited in Book p.12"
    assert len(todo.tree()["items"]) == 1


def test_readding_a_whole_reading_list_offers_only_its_new_children(todo):
    def request(ranges, append=False):
        return {"title": "Reading list: RCV + turnout", "kind": "reading_list", "link": {"ref": "rl-1"},
                "append_new_children": append,
                "children": [{"title": f"Read {r}", "kind": "reading_range", "link": {"ref": f"s1:{r}", "source_id": "s1"}}
                             for r in ranges]}
    first = todo.add(request(["45-47", "80-81"]))
    assert len(first["added_ids"]) == 3
    offer = todo.add(request(["45-47", "80-81", "102-104"]))
    assert (offer["status"], offer["new_children"]) == (m.HAS_NEW, 1)
    assert len(todo.tree()["items"]) == 3                                 # nothing written yet
    accepted = todo.add(request(["45-47", "80-81", "102-104"], append=True))
    assert accepted["status"] == m.CHILDREN_ADDED and len(accepted["added_ids"]) == 1
    assert _titles(todo)[-1] == "Read 102-104"
    assert todo.add(request(["45-47"]))["status"] == m.DUPLICATE


def test_routes_redirect_a_group_to_another_list(todo):
    research = todo.active_list_id()
    chapter = todo.create_list("Chapter 3")["list_id"]
    todo.update_list_settings(research, routes={"entities_to_investigate": {"list_id": chapter}})
    result = todo.add({"title": "Investigate: Ada", "kind": "entity", "link": {"ref": "PERSON|ada"}})
    assert (result["list_id"], result["list_title"], result["group_title"]) == (chapter, "Chapter 3", "Entities to investigate")
    explicit = todo.add({"title": "Note", "list_id": research, "group_key": "writing"})
    assert explicit["list_id"] == research


def test_closing_the_last_child_offers_the_parent_unless_auto_completion_is_on(todo):
    parent = todo.add({"title": "Find info on X", "steps": ["search", "read"]})
    kids = [i["item_id"] for i in todo.tree()["items"] if i["parent_id"] == parent["item_id"]]
    assert todo.set_status(kids[:1], "done")["parent_offers"] == []
    offered = todo.set_status(kids[1:], "done")
    assert offered["parent_offers"] == [parent["item_id"]]
    assert todo.get_item(parent["item_id"])["status"] == "todo"            # offered, never silently ticked
    todo.set_status(kids[1:], "todo")
    todo.update_list_settings(todo.active_list_id(), auto_complete_parents=True)
    todo.set_status(kids[1:], "done")
    assert todo.get_item(parent["item_id"])["status"] == "done"


def test_waiting_keeps_its_reason_and_cascade_closes_children(todo):
    parent = todo.add({"title": "Get the archive scan", "steps": ["email archive"]})
    todo.set_status([parent["item_id"]], "waiting", reason="ILL request")
    assert todo.get_item(parent["item_id"])["status_reason"] == "ILL request"
    assert todo.open_children(parent["item_id"]) == 1
    todo.set_status([parent["item_id"]], "done", cascade=True)
    assert todo.open_children(parent["item_id"]) == 0


def test_indent_outdent_move_and_split_keep_a_consistent_tree(todo):
    a = todo.create_item("A")["item_id"]
    b = todo.create_item("B")["item_id"]
    c = todo.create_item("C", after_id=a)["item_id"]
    assert _titles(todo) == ["A", "C", "B"]
    todo.indent(c)
    assert todo.get_item(c)["parent_id"] == a
    todo.outdent(c)
    assert todo.get_item(c)["parent_id"] is None
    assert _titles(todo) == ["A", "C", "B"]
    todo.shift(b, -2)
    assert _titles(todo) == ["B", "A", "C"]
    steps = todo.split(a, ["one", "- two", ""])["item_ids"]
    assert [todo.get_item(i)["title"] for i in steps] == ["one", "two"]
    with pytest.raises(ValueError):
        todo.move(a, parent_id=steps[0])                                    # never under itself


def test_moving_a_parent_to_a_group_carries_its_children(todo):
    parent = todo.add({"title": "Big task", "steps": ["child"]})
    group = todo.create_group(todo.active_list_id(), "Chapter 1")
    todo.move(parent["item_id"], group_id=group["group_id"])
    rows = todo.tree()["items"]
    assert {r["group_id"] for r in rows} == {group["group_id"]}
    todo.delete_group(group["group_id"])                                     # items are kept, ungrouped
    assert {r["group_id"] for r in todo.tree()["items"]} == {None}


def test_undo_restores_deleted_subtrees_and_removes_created_items(todo):
    parent = todo.add({"title": "Parent", "steps": ["one", "two"]})
    todo.delete_items([parent["item_id"]])
    assert todo.tree()["items"] == []
    todo.undo()
    assert sorted(_titles(todo)) == ["Parent", "one", "two"]
    added = todo.add({"title": "Extra"})
    todo.undo(added["undo_token"])
    assert "Extra" not in _titles(todo)


def test_an_older_change_cannot_be_undone_over_a_later_one(todo):
    item = todo.create_item("Draft")
    todo.update_item(item["item_id"], title="Draft 2")
    with pytest.raises(ValueError):
        todo.undo(item["undo_token"])


def test_flat_views_carry_group_context_and_follow_the_source(todo):
    todo.add({"title": "Read pp. 4-5", "kind": "reading_range", "link": {"ref": "s1:4-5", "source_id": "s1"}})
    ongoing = todo.add({"title": "Find counter-evidence", "kind": "claim", "link": {"ref": "claim-1"}})
    todo.set_status([ongoing["item_id"]], "ongoing")
    todo.create_item("Due soon")
    due = [i for i in todo.tree()["items"] if i["title"] == "Due soon"][0]
    todo.update_item(due["item_id"], due="2026-01-01")
    now = todo.now_view(today="2026-06-01")
    assert [(i["title"], i["group_title"]) for i in now] == [("Find counter-evidence", "Evidence to find"),
                                                             ("Due soon", "")]
    assert [i["title"] for i in todo.for_source("s1")] == ["Read pp. 4-5"]


def test_events_go_out_after_commit_with_completions(todo):
    item = todo.create_item("Task")["item_id"]
    todo.bus_events.clear()
    todo.set_status([item], "done")
    kinds = [event.name for event, _payload in todo.bus_events]
    assert kinds == ["CHANGED", "COMPLETED"]
    assert todo.bus_events[1][1].item_ids == (item,)


def test_scratchpad_lines_import_once_as_sources_to_find(todo):
    pad = "☐ Smith (2019). Turnout and RCV. 10.1234/ABC — cited in Book p.12\nplain line\n☑ Doe (2001). Weather."
    assert todo.scratchpad_import_offer(pad) == 2
    result = todo.import_scratchpad(pad)
    assert result["added"] == 2
    rows = todo.tree()["items"]
    assert {r["status"] for r in rows} == {"todo", "done"}
    assert rows[0]["note"] == "cited in Book p.12" and rows[0]["dedupe_key"] == "10.1234/abc"
    assert todo.scratchpad_import_offer(pad) == 0                         # offered once
    requests = scratch_lines_to_requests(pad)
    assert requests[1].link["ref"] == "weather"


def test_markdown_export_nests_children_under_group_headings(todo):
    parent = todo.add({"title": "Investigate: Ada", "kind": "entity", "link": {"ref": "PERSON|ada"}, "steps": ["bio"]})
    todo.set_status([parent["item_id"]], "ongoing")
    text = todo.export_markdown()
    assert "## Entities to investigate" in text
    assert "- [ ] ▶ Investigate: Ada" in text and "  - [ ] bio" in text


def test_migration_7_is_additive_and_idempotent(todo):
    pm = todo.project_manager
    todo.create_item("Kept")
    pm.db_intelligence.init_tables()                                      # reopening an upgraded project
    versions = [r[0] for r in pm._conn.execute("SELECT version FROM intelligence_schema_migrations")]
    assert 7 in versions and versions.count(7) == 1
    assert _titles(todo) == ["Kept"]


def test_plugin_kinds_and_groups_are_removed_with_their_plugin():
    from core.registries.todo_registry import TodoGroupSpec, TodoKindSpec, TodoRegistry
    registry = TodoRegistry()
    registry.register_group(TodoGroupSpec("zotero_to_read", "Zotero to read", plugin_id="zotero"))
    registry.register_kind(TodoKindSpec("zotero_item", "Zotero item", "zotero_to_read", plugin_id="zotero"))
    registry.remove_by_plugin("zotero")
    assert registry.group("zotero_to_read") is None and registry.kind("zotero_item") is None
