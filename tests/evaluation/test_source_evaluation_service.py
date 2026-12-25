"""Evaluations in a real project: background steps, outdated results, recalculation and the window."""
import copy
import os
import time

import fitz
import pytest
from PySide6.QtWidgets import QApplication, QLabel

from core.evaluation import journal_data as J
from core.evaluation import score_record
from core.events.domains.citation_events import CitationIntent
from core.events.domains.document_events import DocumentEvent, DocumentEventPayload
from core.events.domains.evaluation_events import SourceEvalEvent, SourceEvalEventPayload, SourceEvalIntent, SourceEvalPayload
from core.events.event_bus import EventBus
from core.project_manager import ProjectManager
from core.services.document import source_evaluation_service as module
from core.services.document.source_evaluation_service import SourceEvaluationService

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OLD = {"source_score": 60, "score_computed_at": "2026-01-01T00:00:00+00:00", "score_ledger": [
    {"metric_id": "doi", "label": "DOI Presence", "points": 15, "max_points": 15, "reasoning": "Valid DOI found: 10.1038/x"},
    {"metric_id": "venue", "label": "Venue Quality", "points": 45, "max_points": 60, "reasoning": "SCImago SJR quartile Q2 journal: Nature"}]}


class Citations:
    """Stands in for the online lookup."""
    found = {}

    def extract_metadata(self, path):
        return {"doc_id": path, **self.found}


@pytest.fixture
def world(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    told = []
    monkeypatch.setattr(module, "notify", lambda message, *_a, **options: told.append((message, options)))
    monkeypatch.setattr(Citations, "found", {})
    pm = ProjectManager()
    assert pm.create_project(str(tmp_path / "p.pdfproj"))
    service = SourceEvaluationService(pm, J.JournalData(os.path.join(ROOT, "assets", J.FOLDER)), Citations())

    class World:
        bus = EventBus.get_instance()

        def paper(self, name, text="ISSN 0028-0836\nReferences", **properties):
            path = str(tmp_path / name)
            with fitz.open() as doc:
                doc.new_page().insert_text((72, 72), text)
                doc.save(path)
            pm.db_graph.ensure_source_entity(path)
            entity = pm.get_source_entity_by_path(path)
            entity.properties.update(copy.deepcopy(properties))
            pm.db_graph.upsert_entity(entity)
            return path

        def wait(self, done, seconds=20):
            end = time.monotonic() + seconds
            while not done() and time.monotonic() < end:
                app.processEvents()
                time.sleep(0.005)
            assert done()

        def settle(self):
            for _ in range(40):
                app.processEvents()
                time.sleep(0.005)

        def ask(self, path, **given):
            self.bus.source_eval_action_requested.emit(SourceEvalIntent.RUN_EVALUATION, SourceEvalPayload(pdf_path=path, **given))

    world = World()
    world.pm, world.service, world.told, world.app = pm, service, told, app
    yield world
    service.shutdown()
    for signal, slot in ((world.bus.document_added, service._on_document_added), (world.bus.project_loaded, service._on_project_loaded),
                         (world.bus.discovery_state_changed, service._on_discovery_state_changed),
                         (world.bus.source_eval_action_requested, service._on_eval_action_requested),
                         (world.bus.source_eval_state_changed, service._on_eval_state_changed),
                         (world.bus.citation_action_requested, service._on_citation_action)):
        signal.disconnect(slot)
    app.processEvents()
    pm._conn.close()


def test_an_evaluation_is_stored_with_method_data_dates_and_inputs(world):
    path = world.paper("a.pdf")
    world.ask(path, doi="https://doi.org/10.1000/ABC", journal="Nature", issn="0028-0836")
    world.wait(lambda: world.service.get_record(path))
    record = world.service.get_record(path)
    assert record.method == score_record.METHOD and record.status == J.CLEAR
    assert record.data == world.service.data.versions() and all(record.data.values())
    assert (record.inputs["doi"], record.inputs["journal"], record.inputs["issns"]) == ("10.1000/abc", "Nature", ["00280836"])
    assert world.service.outdated_reason(path) == ""


def test_opening_a_project_changes_nothing_and_offers_once(world):
    path = world.paper("a.pdf", **OLD)
    before = world.pm.get_source_entity_by_path(path).properties
    world.service._on_project_loaded()
    world.wait(lambda: world.told)
    world.settle()
    assert world.pm.get_source_entity_by_path(path).properties == before
    (message, options), = world.told
    assert "1 source evaluation" in message and options["action"].action_id == module.RECALCULATE_ACTION


def test_an_edited_citation_does_not_replace_an_outdated_result(world):
    path = world.paper("a.pdf", **OLD)
    world.bus.citation_action_requested.emit(CitationIntent.UPDATE_ENTRY, SourceEvalPayload(context={}))
    payload = SourceEvalPayload()
    payload.data = {"doc_id": path, "doi": "10.1000/new"}
    world.service._on_citation_action(CitationIntent.UPDATE_ENTRY, payload)
    world.settle()
    assert world.service.get_record(path).method == 1 and not world.service._workers


def test_recalculating_handles_every_outdated_source_and_keeps_history(world):
    paths = [world.paper(f"{n}.pdf", **OLD) for n in range(3)]
    fresh = world.paper("new.pdf")
    assert world.service.recalculate_outdated() == 3
    assert world.service.recalculate_outdated() == 0, "a second click does not queue them twice"
    world.wait(lambda: any("Recalculated: 3" in message for message, _ in world.told))
    for path in paths:
        record = world.service.get_record(path)
        assert record.method == score_record.METHOD and record.inputs["journal"] == "Nature"
        assert record.history == [OLD]
    assert world.service.get_record(fresh) is None and world.service.outdated_paths() == []


def test_newer_data_marks_a_result_as_outdated(world, monkeypatch):
    path = world.paper("a.pdf")
    world.ask(path, doi="10.1000/abc", journal="Nature")
    world.wait(lambda: world.service.get_record(path))
    monkeypatch.setattr(world.service.data, "versions", lambda: {"openalex": "", "doaj": "", "retractions": "2099-01-01"})
    assert "Newer" in world.service.outdated_reason(path) and world.service.outdated_paths() == [path]


def test_the_citation_record_is_completed_and_never_overwritten(world, monkeypatch):
    path = world.paper("a.pdf")
    world.pm.upsert_citation({"doc_id": path, "title": "My own title", "doi": "10.1000/abc"})
    monkeypatch.setattr(Citations, "found", {"title": "Other", "doi": "10.1000/ABC", "journal": "Nature", "issn": "0028-0836"})
    world.ask(path)
    world.wait(lambda: world.service.get_record(path))
    stored = world.pm.get_citation(path)
    assert (stored["title"], stored["journal"], stored["issn"]) == ("My own title", "Nature", "0028-0836")
    assert world.service.get_record(path).inputs["issns"] == ["00280836"]


def test_details_of_another_paper_in_the_file_are_not_taken(world, monkeypatch):
    path = world.paper("a.pdf")
    world.pm.upsert_citation({"doc_id": path, "title": "Mine", "doi": "10.1000/abc"})
    monkeypatch.setattr(Citations, "found", {"doi": "10.9999/cited", "journal": "Science"})
    asked = []
    world.bus.source_eval_state_changed.connect(lambda event, payload: asked.append(payload) if event == SourceEvalEvent.METADATA_REQUESTED else None)
    world.ask(path)
    world.settle()
    # The printed ISSN identifies the journal, so there is nothing to ask for.
    world.wait(lambda: world.service.get_record(path))
    record = world.service.get_record(path)
    assert record.inputs["journal"] == "" and record.inputs["issns"] == ["00280836"] and not asked


def test_skipped_details_still_give_a_result(world):
    path = world.paper("a.pdf", text="nothing here")

    def answer(event, payload):
        if event == SourceEvalEvent.METADATA_REQUESTED:
            assert payload.missing_fields == ["doi", "journal"]
            world.bus.source_eval_state_changed.emit(SourceEvalEvent.METADATA_PROVIDED, SourceEvalEventPayload(
                pdf_path=path, correlation_id=payload.correlation_id))
    world.bus.source_eval_state_changed.connect(answer)
    world.ask(path)
    world.wait(lambda: world.service.get_record(path))
    world.bus.source_eval_state_changed.disconnect(answer)
    assert world.service.get_record(path).status == J.NO_INPUT


def test_window_shows_outdated_then_retracted_with_history(world):
    from gui.components.dialogs.source_metrics_dialog import SourceMetricsDialog
    path = world.paper("a.pdf", **OLD)
    window = SourceMetricsDialog(path, world.service)
    window.show()

    def text():
        world.app.processEvents()
        return " ".join(label.text() for label in window.findChildren(QLabel) if label.isVisible())
    assert "Outdated" in text() and "Earlier score: 60 of 100" in text() and not window._history_btn.isVisible()
    assert window._journal_edit.text() == "Nature"
    window._doi_edit.setText("https://doi.org/10.1016/S0140-6736(97)11096-0")
    window._rescore_btn.click()
    assert not window._rescore_btn.isEnabled()
    world.wait(lambda: window._rescore_btn.isEnabled())
    assert "RETRACTED" in text() and "Outdated" not in text() and "Document checks met: 0%" in text()
    assert "Retraction Watch, data of" in text() and window._history_btn.isVisible()
    window._history_btn.click()
    assert "SCImago SJR quartile Q2" in window._detail.toPlainText()
    window.close()
