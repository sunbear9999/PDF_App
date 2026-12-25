import fitz

from core.models.intelligence_models import EntityMention
from core.models.producer_models import deterministic
from core.services.extraction.pdf_layout_parser import PDFLayoutParser
from core.services.extraction.sentence_segmentation_service import SentenceSegmentationService
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.entities.publish import MentionPublisher, rebuild_canonical
from core.services.intelligence.entity_reading_links import entity_links
from tools.extraction_eval.pipeline_run import _memory_project, _save_sentences

TEXTS = ["Officers in Tekanto voted for the new cabildo.", "Later the people of Tekanto sent a petition."]


def _project(tmp_path):
    path = tmp_path / "doc.pdf"
    document = fitz.open()
    for text in TEXTS:
        document.new_page().insert_text((72, 100), text, fontsize=11)
    document.save(path)
    blocks = PDFLayoutParser().parse(str(path), "doc.pdf")
    pm = _memory_project()
    sentences = SentenceSegmentationService().segment(blocks, "doc.pdf")
    _save_sentences(pm.db_intelligence, sentences, "doc.pdf")
    service = ArtifactService(pm)
    mentions = []
    for sentence in sentences:
        start = sentence["text"].index("Tekanto")
        evidence = service.db.list_artifacts(source_id="doc.pdf", artifact_type="sentence", limit=10)
        evidence_id = next(r["artifact_id"] for r in evidence if r["storage_ref_id"] == sentence["sentence_id"])
        mentions.append(EntityMention("Tekanto", "LOCATION", doc_id="doc.pdf", sentence_id=sentence["sentence_id"],
                                      char_start=start, char_end=start + 7, normalized_key="tekanto",
                                      page_num=sentence["page_num"], block_id=sentence["block_id"],
                                      extractor_id="general_ner", metadata={"evidence_artifact_id": evidence_id}))
    result = MentionPublisher(service, {"general_ner": deterministic("general_ner")}, {"id": "doc.pdf"}).publish(
        mentions, {}, lambda: False)
    for canonical, (kind, key) in result.rebuild.items():
        rebuild_canonical(service.db, canonical, kind, key)
    return pm, fitz.open(path), {b.block_id: b for b in blocks}


def test_mentions_become_hover_hits_that_step_through_the_entity(tmp_path):
    pm, document, blocks = _project(tmp_path)
    first = entity_links(pm.db_intelligence, document, "doc.pdf", [0], blocks)
    assert len(first) == 1 and first[0]["kind"] == "entity" and first[0]["label"] == "Tekanto (Place)"
    x0, _y0, x1, _y1 = first[0]["rects"][0]
    assert 0 < x1 - x0 < 60                              # the word, not the line
    assert "mention 1 of 2 here" in first[0]["preview_text"]
    assert first[0]["target_page"] == 1 and first[0]["previous_page"] == 1   # wraps around
    second = entity_links(pm.db_intelligence, document, "doc.pdf", [1], blocks)[0]
    assert first[0]["next_mention_id"] == second["source_artifact_id"]
    assert second["target_page"] == 0
