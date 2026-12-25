"""Saved scratchpads: app appends are deduplicated, never rewrite user text, and survive racing saves."""
from core.services.scratchpad_service import ScratchpadService
from tests.services.intelligence.vector_fakes import Project


class Bus:
    def __init__(self):
        self.events = []
        self.gui_action_requested = self

    def emit(self, event, payload):
        self.events.append((event, payload))


def _service():
    pm = Project()
    bus = Bus()
    return pm, bus, ScratchpadService(pm, bus)


def test_pads_are_saved_with_the_project_and_bound_to_their_dock():
    pm, _bus, service = _service()
    service.save_pad("p1", "first thought", title="Ideas", dock="ScratchDock_1")
    service.save_pad("p2", "second", dock="ScratchDock_1")              # the dock now shows another pad
    assert service.pad_for_dock("ScratchDock_1")["id"] == "p2"
    assert {p["id"]: p["dock"] for p in service.list_pads()} == {"p1": "", "p2": "ScratchDock_1"}
    assert ScratchpadService(pm).get_pad("p1")["text"] == "first thought"     # read back from metadata
    service.delete_pad("p1")
    assert [p["id"] for p in service.list_pads()] == ["p2"]


def test_append_unique_creates_the_to_find_pad_and_skips_known_works():
    _pm, bus, service = _service()
    first = service.append_unique("to_find", ["☐ Smith (2019). Turnout. 10.1/ABC"], ["10.1/abc"], title="To find")
    assert (first["added"], first["title"]) == (1, "To find")
    again = service.append_unique("to_find", ["☐ Smith 2019 again", "☐ Doe (2001). Weather."], ["10.1/ABC", "weather"])
    assert (again["added"], again["skipped"]) == (1, 1)
    pad = service.get_pad(first["pad_id"])
    assert pad["text"].splitlines() == ["☐ Smith (2019). Turnout. 10.1/ABC", "☐ Doe (2001). Weather."]
    assert [p.appended for _e, p in bus.events] == [("☐ Smith (2019). Turnout. 10.1/ABC",), ("☐ Doe (2001). Weather.",)]


def test_a_save_based_on_an_old_revision_keeps_lines_an_app_appended():
    _pm, _bus, service = _service()
    pad = service.append_unique("to_find", ["☐ A"], ["a"])
    service.save_pad(pad["pad_id"], "☐ A\nmy note\n", base_revision=pad["revision"])
    service.append_unique("to_find", ["☐ B"], ["b"])
    stale = service.save_pad(pad["pad_id"], "☐ A\nmy note edited\n", base_revision=pad["revision"] + 1)
    assert stale["merged"] and stale["text"].splitlines() == ["☐ A", "my note edited", "☐ B"]
    assert service.get_pad(pad["pad_id"])["text"] == stale["text"]


def test_unreadable_store_is_reported_not_overwritten():
    pm, _bus, service = _service()
    pm.set_metadata("scratchpads_v1", "{broken")
    try:
        service.save_pad("p1", "text")
    except ValueError as error:
        assert "could not be read" in str(error)
    assert pm.get_metadata("scratchpads_v1") == "{broken"
