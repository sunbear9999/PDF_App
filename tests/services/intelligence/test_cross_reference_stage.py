from types import SimpleNamespace

from core.models.extraction_models import DocumentBlock
from core.models.producer_contract import ProducerContext
from core.registries.pattern_detector_registry import PatternDetectorRegistry
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.producers.cross_refs_producer import CrossReferencesProducer
from tools.extraction_eval.pipeline_run import _memory_project


def _block(index, text, block_type="paragraph"):
    block = DocumentBlock(f"d_p1_b{index}", "d", 1, block_type, text, text)
    block.structure = {"region": "body"}
    return block


def _run(pm, blocks):
    registry = PatternDetectorRegistry()
    registry.seed_builtin_packs()
    des = SimpleNamespace(get_blocks=lambda _s: blocks, get_citation_index=lambda _s: None)
    producer = CrossReferencesProducer(des, ArtifactService(pm), registry)
    return producer.run(ProducerContext(source={"id": "d"}, source_id="d", stage="cross_references",
                                        category="document"))


def test_references_are_published_with_a_link_to_their_caption_and_retired_when_gone():
    pm = _memory_project()
    blocks = [_block(0, "Terms are listed in Table 8.1 and Chapter 9."), _block(1, "TABLE 8.1 Kin terms", "caption")]
    result = _run(pm, blocks)
    assert result.diagnostics == {"references": 2, "resolved": 1}
    db = pm.db_intelligence
    refs = {r["exact_text"]: r for r in db.list_artifacts(source_id="d", artifact_type="cross_reference", limit=10)}
    assert refs["Chapter 9"]["metadata"]["unresolved"] and refs["Chapter 9"]["metadata"]["resolution_reason"] == "no_target"
    edges = [e for e in db.list_edges(refs["Table 8.1"]["artifact_id"]) if e["edge_type"] == "refers_to"]
    caption = db.get_artifact(edges[0]["target_artifact_id"])
    assert caption["artifact_type"] == "caption" and caption["locator"]["block_id"] == "d_p1_b1"
    assert {r["artifact_id"] for r in db.document_link_sources("d", [1])} >= {refs["Table 8.1"]["artifact_id"]}
    blocks[0] = _block(0, "Terms are listed below.")
    _run(pm, blocks)
    assert db.get_artifact(refs["Table 8.1"]["artifact_id"])["status"] == "superseded"
