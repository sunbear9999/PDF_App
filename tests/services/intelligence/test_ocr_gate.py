"""Intelligence never 'completes' on a scan: the parse stage blocks with needs_ocr."""
from types import SimpleNamespace

import fitz
import pytest

from core.models.intelligence_models import ProcessingStage, StageStatus
from core.models.producer_contract import ProducerBlocked, ProducerContext
from core.services.intelligence.producers import extraction_producers
from core.services.intelligence.producers.extraction_producers import ExtractionProducer
from core.services.intelligence import source_intelligence_events
from core.events.domains.tool_events import OCRStatus, OCRStatusPayload
from tests.services.intelligence.test_producers_and_scheduler import _complete, _setup

PARSED = ProcessingStage.PARSED_BLOCKS.value


def _scan(tmp_path, pages=3):
    doc = fitz.open()
    for _ in range(pages):
        page = doc.new_page()
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 30, 30), 0)
        pix.clear_with(180)
        page.insert_image(page.rect, pixmap=pix)
    path = tmp_path / "scan.pdf"
    doc.save(path)
    doc.close()
    return str(path)


def _context(source):
    return ProducerContext(source=source, source_id=source["id"], stage=PARSED,
                           category="document", producer_version="1.0", settings={})


class _Extraction:
    def __init__(self, blocks):
        self.blocks = blocks

    def refresh_blocks(self, _source_id):
        return self.blocks

    get_blocks = refresh_blocks


class _Artifacts:
    def sync_extraction_artifacts(self, *_args, **_kwargs):
        return ["artifact:block"]


def test_scanned_pdf_blocks_parsing_before_extraction(tmp_path):
    extraction = _Extraction(blocks=["never read"])
    producer = ExtractionProducer(PARSED, extraction, _Artifacts())
    source = {"id": "s1", "path": _scan(tmp_path), "source_type": "pdf"}
    with pytest.raises(ProducerBlocked) as raised:
        producer.run(_context(source))
    assert raised.value.reason == "needs_ocr"
    assert raised.value.details["path"] == source["path"]
    assert "ocr_engine_ready" in raised.value.details
    assert str(raised.value).startswith("Needs OCR:")


def test_zero_blocks_never_counts_as_complete(tmp_path):
    producer = ExtractionProducer(PARSED, _Extraction(blocks=[]), _Artifacts())
    docx = {"id": "s2", "path": str(tmp_path / "empty.docx"), "source_type": "docx"}
    with pytest.raises(ProducerBlocked) as raised:
        producer.run(_context(docx))
    assert raised.value.reason == "no_text"


def test_image_without_engine_asks_for_the_engine(tmp_path, monkeypatch):
    monkeypatch.setattr(extraction_producers, "ocr_engine_status",
                        lambda: {"ready": False, "path": "", "error": "missing"})
    producer = ExtractionProducer(PARSED, _Extraction(blocks=[]), _Artifacts())
    image = {"id": "s3", "path": str(tmp_path / "a.png"), "source_type": "image"}
    with pytest.raises(ProducerBlocked) as raised:
        producer.run(_context(image))
    assert raised.value.reason == "needs_ocr_engine"


def test_scheduler_records_blocked_with_reason_and_dependents_wait(tmp_path):
    pm, scheduler, _ = _setup()
    pm.sources = [{"id": "s1", "path": _scan(tmp_path), "source_type": "pdf"}]
    _complete(scheduler, "source_registered")
    result = _complete(scheduler, PARSED)
    assert result["status"] == StageStatus.BLOCKED.value
    assert result["reason"] == "needs_ocr"
    assert result["details"]["image_only_pages"] == [1, 2, 3]
    statuses = pm.db_intelligence.get_stage_statuses("s1")
    assert statuses[PARSED]["status"] == "blocked"
    assert "Needs OCR" in statuses[PARSED]["error_text"]
    downstream = scheduler.run_stage_now("s1", "sections")
    assert downstream["status"] == "blocked" and PARSED in downstream["error"]


def test_completed_in_place_ocr_resumes_processing():
    calls = []
    service = SimpleNamespace(
        project_manager=SimpleNamespace(get_source_record_by_path=lambda path: {"id": "s9"}),
        artifact_service=SimpleNamespace(mark_source_stale=lambda sid: calls.append(("stale", sid))),
        scheduler=SimpleNamespace(enqueue_source=lambda sid: calls.append(("enqueue", sid))),
        run_after_hashing=lambda _path, then: then(),
    )
    done = OCRStatusPayload(status=OCRStatus.COMPLETE, file_path="/x.pdf", mode="replace")
    source_intelligence_events.ocr_completed(service, OCRStatus.COMPLETE, done)
    assert calls == [("stale", "s9"), ("enqueue", "s9")]
    calls.clear()
    copy = OCRStatusPayload(status=OCRStatus.COMPLETE, file_path="/x.pdf", mode="save_new")
    source_intelligence_events.ocr_completed(service, OCRStatus.COMPLETE, copy)
    source_intelligence_events.ocr_completed(service, OCRStatus.RUNNING, done)
    assert calls == []
