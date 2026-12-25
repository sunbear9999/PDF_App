"""“Looks done” detection: sources found, ranges read, jobs finished, claims connected; dismissals stick."""
import pytest

from core.services.todo import TodoService, detection, housekeeping
from core.services.todo.detectors import TodoDetectors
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
    pm._conn.execute("CREATE TABLE IF NOT EXISTS citations (doc_id TEXT, title TEXT, year TEXT, doi TEXT, "
                     "source_provider TEXT)")
    pm.get_source_record_by_path = lambda path: {"id": "s1"} if path == "/books/a.pdf" else None
    return TodoService(pm, Bus())


def _find(title, doi="", year=2019):
    from core.services.todo.exporting import work_key
    return {"title": f"Find: {title}", "kind": "source_to_find",
            "link": {"ref": work_key(doi, title), "doi": doi, "title": title, "year": year}}


def test_a_cited_work_looks_done_once_it_is_in_the_project_and_a_dismissal_sticks(todo):
    by_doi = todo.add(_find("Ranked ballots and turnout", "10.1234/rb"))
    by_title = todo.add(_find("The Politics of Ballot Exhaustion in Cities"))
    other = todo.add(_find("Something not imported yet at all"))
    assert detection.sweep_found_sources(todo) == []
    todo.project_manager._conn.execute("INSERT INTO citations VALUES ('a.pdf', 'x', '2019', '10.1234/RB', '')")
    todo.project_manager.sources.append({"id": "s2", "title": "The politics of ballot exhaustion in cities"})
    found = detection.sweep_found_sources(todo)
    assert sorted(found) == sorted([by_doi["item_id"], by_title["item_id"]])
    assert todo.get_item(other["item_id"])["suggestion"] == {}
    assert todo.get_item(by_doi["item_id"])["status"] == "todo"          # suggested, never ticked
    todo.dismiss_suggestion([by_doi["item_id"]])
    assert detection.sweep_found_sources(todo) == []                    # not offered again for the same reason
    assert todo.get_item(by_doi["item_id"])["suggestion"]["dismissed"] == [detection.FOUND_REASON]


def test_cited_works_already_in_the_project_are_not_imported(todo):
    todo.project_manager.sources.append({"id": "s2", "title": "Ranked ballots and turnout in cities"})
    result = todo.import_missing_works([_find("Ranked ballots and turnout in cities"), _find("A new lead to chase")])
    assert (result["added"], result["in_project"]) == (1, 1)


def test_a_range_looks_done_when_the_reader_settles_on_its_last_page(todo):
    item = todo.add({"title": "Read pp. 45–47 — Book A", "kind": "reading_range",
                     "link": {"ref": "s1:page:44-46", "source_id": "s1", "unit_kind": "page", "start": 44, "end": 46}})
    assert detection.range_reached(todo, 44, path="/books/a.pdf") == []          # only started
    assert detection.range_reached(todo, 45, source_id="s2") == []               # another source
    assert detection.range_reached(todo, 46, path="/books/a.pdf") == [item["item_id"]]
    assert todo.get_item(item["item_id"])["suggestion"]["reason"] == "You read to p. 47"


def test_housekeeping_is_ticked_when_its_job_finishes_and_claims_look_done_when_connected(todo):
    index = todo.add(housekeeping.index_request("s1", "Book A"))
    ocr = todo.add(housekeeping.ocr_request("s2", "/books/b.pdf", stage="document_parse"))
    assert detection.stage_finished(todo, "s1", "embeddings", "failed")["action"] == "none"
    done = detection.stage_finished(todo, "s1", "embeddings", "complete")
    assert done["action"] == "done" and todo.get_item(index["item_id"])["status"] == "done" and done["undo_token"]
    detection.stage_finished(todo, "s2", "document_parse", "complete")
    assert todo.get_item(ocr["item_id"])["status"] == "done"
    claim = todo.add({"title": "Find evidence: “RCV raises turnout”", "kind": "claim", "link": {"ref": "node:n1"}})
    assert detection.claim_connected(todo, ["n9", "n1"]) == [claim["item_id"]]
    assert todo.get_item(claim["item_id"])["suggestion"]["reason"].startswith("A new connection")


def test_detectors_queue_work_off_the_emitting_thread_and_skip_when_nothing_is_open(todo):
    from types import SimpleNamespace
    calls = []
    detectors = TodoDetectors(todo, bus=None, scheduler=None)
    try:
        detectors._on_stage("s1", "embeddings", "complete")                     # nothing open: no write
        claim = todo.add({"title": "Claim", "kind": "claim", "link": {"ref": "node:n1"}})
        detectors._on_edge(None, SimpleNamespace(edge_model=SimpleNamespace(source="n1", target="n2")))
        detectors.submit("k", lambda service, value: calls.append(value), "old")
        detectors.submit("k", lambda service, value: calls.append(value), "new")   # replaces the queued one
        detectors.drain()
        assert calls == ["new"]
        assert todo.get_item(claim["item_id"])["suggestion"]["reason"]
    finally:
        detectors.stop()


def test_the_index_notice_offers_later_and_it_adds_housekeeping_items(todo):
    class Notifications:
        def __init__(self):
            self.actions, self.shown = {}, []

        def register_action(self, action_id, callback, **_):
            self.actions[action_id] = callback

        def notify(self, message, level="info", **options):
            self.shown.append((message, options))
    notes = Notifications()
    housekeeping.install(notes, todo)
    action = housekeeping.later_action(["s1"], {"s1": "Book A"})
    notes.actions[action.action_id](action.payload)
    [item] = todo.tree()["items"]
    assert item["title"] == "Index “Book A” for meaning search" and item["command"] == housekeeping.REINDEX_COMMAND
    assert notes.shown[-1][1]["action"].action_id == "todo.undo"
    notes.actions[action.action_id](action.payload)
    assert notes.shown[-1][0].startswith("Already on your To-do list")
