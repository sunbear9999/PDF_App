"""To-do add points: request builders, resolving linked things, path → source ids."""
import pytest

from core.models import todo_models as m
from core.services.todo import TodoService
from gui.components.reading_list.todo_requests import list_todo_request, range_todo_request
from gui.components.todo_requests import (claim_request, entity_request, merge_ref, merge_request, passage_request,
                                          term_request)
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
    pm._conn.execute("PRAGMA foreign_keys = ON")
    pm.get_source_record_by_path = lambda path: {"id": "s1"} if path == "/books/a.pdf" else None
    return TodoService(pm, Bus())


RESULT = {
    "request": {"terms": [{"text": "RCV"}, {"text": "voter turnout"}]},
    "source_titles": {"s1": "Book A"},
    "ranges": [{"source_id": "s1", "unit_kind": "page", "start": 44, "end": 46, "place": "pp. 45–47",
                "source_title": "Book A", "terms": [0, 1], "jump_artifact_id": "blk-1", "section": "Ch. 3"}],
    "sources": [{"title": "Ranked ballots", "authors": ["Smith"], "year": 2019, "doi": "10.1234/X", "terms": [0],
                 "context": [{"source_id": "s1", "page": 11}], "jump_artifact_id": "m-1"}],
}


def test_entity_refs_match_across_add_points():
    row = {"artifact_id": "e1", "exact_text": "Jane Doe", "metadata": {"entity_type": "PERSON"},
           "storage_ref_id": "PERSON|jane doe"}
    lookup = {"artifact_id": "e1", "name": "Jane Doe", "entity_type": "PERSON", "type_label": "Person"}
    first, second = entity_request(row), entity_request(lookup)
    assert first["link"]["ref"] == second["link"]["ref"] == "entity:e1"
    assert first["kind"] == "entity" and first["widget"]["type"] == "entity_chip"
    assert "Jane Doe" in first["title"]


def test_merge_pairs_are_one_item_whichever_side_comes_first():
    a, b = {"artifact_id": "e1", "exact_text": "RCV"}, {"artifact_id": "e2", "exact_text": "Ranked choice voting"}
    assert merge_request(a, b)["link"]["ref"] == merge_request(b, a)["link"]["ref"] == merge_ref("e2", "e1")


def test_passage_claim_and_term_requests():
    passage = passage_request("A long passage " * 80, path="/books/a.pdf", page=4)
    assert passage["kind"] == "passage" and passage["widget"]["type"] == "quote"
    assert len(passage["widget"]["text"]) <= 600 and "p. 5" in passage["origin"]["label"]
    claim = claim_request("n1", "Voting reform raises turnout", preset="Find disagreeing sources")
    assert claim["steps"] and claim["title"].startswith("Find disagreeing sources")
    assert claim["link"]["ref"] == "node:n1"
    term = term_request("ranked choice turnout", "why", "angle", [("🎓 Scholar", "scholar")])
    assert term["widget"]["buttons"] == [["🎓 Scholar", "scholar"]] and term["link"]["ref"].startswith("term:")


def test_reading_list_requests(todo):
    terms = ["RCV", "voter turnout"]
    window = RESULT["ranges"][0]
    request = range_todo_request(window, terms)
    assert request["title"] == "Read pp. 45–47 — Book A"
    assert request["link"]["source_id"] == "s1" and request["link"]["artifact_id"] == "blk-1"
    whole = list_todo_request(RESULT)
    assert whole["kind"] == "reading_list" and len(whole["children"]) == 2
    first = todo.add(whole)
    assert first["group_title"] == "Reading lists to read"
    grown = dict(RESULT, ranges=RESULT["ranges"] + [dict(window, start=80, end=81, place="pp. 81–82")])
    again = todo.add(list_todo_request(grown))
    assert again["status"] == m.HAS_NEW and again["new_children"] == 1
    saved = list_todo_request(RESULT, saved_id="abc", saved_name="My list")
    assert saved["link"]["ref"] == "saved:abc" and saved["title"] == "Reading list: My list"


def test_resolve_linked_follows_each_kinds_completion_policy(todo):
    merge = todo.add(merge_request({"artifact_id": "e1", "exact_text": "A"}, {"artifact_id": "e2", "exact_text": "B"}))
    search = todo.add(term_request("ranked choice"))
    entity = todo.add(entity_request({"artifact_id": "e9", "name": "X"}))
    done = todo.resolve_linked("merge_review", merge_ref("e2", "e1"), "Decided")
    assert done["action"] == "done" and todo.get_item(merge["item_id"])["status"] == "done"
    todo.undo(done["undo_token"])
    assert todo.get_item(merge["item_id"])["status"] == "todo"
    suggested = todo.resolve_linked("search_term", term_request("ranked choice")["link"]["ref"], "Searched scholar")
    assert suggested["action"] == "suggested"
    item = todo.get_item(search["item_id"])
    assert item["status"] == "todo" and item["suggestion"]["reason"] == "Searched scholar"
    assert todo.resolve_linked("entity", "entity:e9", "x")["action"] == "none"
    assert todo.get_item(entity["item_id"])["status"] == "todo"
    assert todo.resolve_linked("merge_review", "nothing|here", "Decided")["item_ids"] == []


def test_a_passage_from_an_open_file_is_linked_to_its_source(todo):
    result = todo.add(passage_request("Turnout rose by four points.", path="/books/a.pdf", page=3))
    assert todo.get_item(result["item_id"])["source_id"] == "s1"
    assert [i["item_id"] for i in todo.for_source(path="/books/a.pdf")] == [result["item_id"]]
    unknown = todo.add(passage_request("Elsewhere.", path="/other.pdf"))
    assert todo.get_item(unknown["item_id"])["source_id"] in (None, "")
