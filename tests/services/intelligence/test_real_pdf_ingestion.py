"""Exercise actual local PDFs through segmentation, publication and reruns.

PDF files are optional workspace inputs, never fabricated replacements. The
provisional role fixture remains usable when those documents are unavailable.
"""
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.models.producer_contract import ProducerContext
from core.services.extraction.pdf_layout_parser import PDFLayoutParser
from core.services.extraction.section_structure_extractor import SectionStructureExtractor
from core.services.extraction.semantic_block_service import SemanticBlockService
from core.services.extraction.sentence_segmentation_service import (
    SentenceSegmentationService, normalize_extracted_text,
)
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.producers.claims_producer import ClaimsProducer
from core.services.intelligence.sentence_classifier_service import SentenceClassifierService

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "tests/fixtures/intelligence/pdf_argument_roles_v1.json"
SOURCE = "CaseLaw_United_States_v_James_Many_White_Horses_2020-07-06.pdf"
ITEMS = json.loads(FIXTURE.read_text())["items"]


@pytest.mark.parametrize("source", sorted({item["source"] for item in ITEMS}))
def test_gold_excerpts_reconstruct_from_exact_live_pdf_spans(source):
    path = ROOT / source
    if not path.is_file():
        pytest.skip("Local evaluation PDF is not available")
    blocks = {block.block_id: block for block in PDFLayoutParser().parse(str(path), source)}
    for item in ITEMS:
        if item["source"] != source:
            continue
        excerpts = []
        for span in item["source_spans"]:
            block = blocks[span["block_id"]]
            assert span["page"] == block.page_num
            raw = block.exact_text[span["char_start"]:span["char_end"]]
            excerpts.append(normalize_extracted_text(raw))
        assert " ".join(excerpts) == item["text"]


def test_live_pdf_argument_publication_is_grounded_idempotent_and_review_safe():
    path = ROOT / SOURCE
    if not path.is_file():
        pytest.skip("Local evaluation PDF is not available")
    blocks = PDFLayoutParser().parse(str(path), SOURCE)
    SectionStructureExtractor(SemanticBlockService()).extract(blocks)
    sentences = SentenceSegmentationService().segment(blocks, SOURCE)
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:"), list_sources=lambda **_: [])
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    _save_sentences(pm.db_intelligence, sentences)
    producer = ClaimsProducer(pm, ArtifactService(pm), SentenceClassifierService(model_dir="/nonexistent"))
    context = ProducerContext(source={"id": SOURCE}, source_id=SOURCE, stage="claims", category="document")
    first = producer.run(context)
    assert 0 < len(first.output_ids) < len(sentences)
    for unit_id in first.output_ids:
        unit = pm.db_intelligence.get_artifact(unit_id)
        parent = pm.db_intelligence.get_artifact(unit["parent_artifact_id"])
        assert unit["exact_text"] == parent["exact_text"]
        assert unit["locator"] == parent["locator"]
        assert unit["metadata"]["argument_role"] != "unknown"
    target = first.output_ids[0]
    pm.db_intelligence.save_artifact_revision(target, metadata={"argument_role": "evidence"}, review_state="corrected")
    second = producer.run(context)
    assert second.output_ids == first.output_ids
    assert pm.db_intelligence.get_artifact(target)["metadata"]["argument_role"] == "evidence"
    assert len(pm.db_intelligence.list_artifacts(source_id=SOURCE, artifact_type="sentence")) == len(sentences)
    pm._conn.close()


def _save_sentences(db, sentences):
    for sentence in sentences:
        locator = {"page": sentence["page_num"], "block_id": sentence["block_id"],
                   "char_start": sentence["char_start"], "char_end": sentence["char_end"]}
        if sentence.get("source_spans"):
            locator["source_spans"] = sentence["source_spans"]
        db.upsert_artifact(ArtifactRecord(
            artifact_id=sentence["sentence_id"], source_id=SOURCE,
            artifact_type="sentence", storage_ref_type="sentence",
            storage_ref_id=sentence["sentence_id"], exact_text=sentence["text"],
            locator=locator, section_path=sentence["section_path"],
            metadata={"block_type": sentence["block_type"], "is_fragment": sentence["is_fragment"]},
        ))
