"""Evidence rollups: polarity, inheritance direction, de-duplication, sources, critiques, speed."""
import time

from core.models.ontology_model import EntityModel, RelationModel
from core.models.workspace_models import EdgeModel, NodeModel, WorkspaceModel
from core.ontology import rollup_contract as C
from core.ontology.registry import OntologyRegistry
from core.ontology.rollups import RollupIndex, clear_cache, rollup_metrics
from core.services.knowledge.graph_analysis_service import GraphAnalysisService


def _entity(eid, etype="entity.quote", **props):
    return EntityModel(id=eid, entity_type=etype, properties=props, state={})


def _rel(source, target, rtype, **props):
    return RelationModel(id=f"{source}>{target}", source_id=source, target_id=target, relation_type=rtype, properties=props)


def _metrics(entities, relations, node_id):
    clear_cache()
    lookup = {e.id: e for e in entities}
    return rollup_metrics(lookup[node_id], relations, lookup.get, OntologyRegistry())


def _counter_case():
    """Claim C, counterargument X contradicting it, three quotes supporting X, one quote against X."""
    entities = [_entity("C", "entity.claim", text="Claim"), _entity("X", "entity.counterargument", text="Objection")]
    relations = [_rel("X", "C", "relation.contradicts")]
    for index in range(3):
        entities.append(_entity(f"q{index}", pdf_path=f"/docs/d{index}.pdf"))
        relations.append(_rel(f"q{index}", "X", "relation.supports"))
    entities.append(_entity("r", pdf_path="/docs/d9.pdf"))
    relations.append(_rel("r", "X", "relation.contradicts"))
    return entities, relations


def test_counterargument_supporters_become_against_on_claim_via_it():
    entities, relations = _counter_case()
    metrics = _metrics(entities, relations, "C")
    assert metrics[C.METRIC_AGAINST] == 3
    assert metrics[C.METRIC_FOR] == 1  # the quote rebutting X is rebuttal context for C
    via = {row["node_id"]: row for row in metrics[C.METRIC_VIA]}
    assert via["X"]["against"] == 3 and via["X"]["for"] == 1


def test_claim_supporters_never_flow_back_to_counterargument():
    entities, relations = _counter_case()
    entities.append(_entity("s", pdf_path="/docs/s.pdf"))
    relations.append(_rel("s", "C", "relation.supports"))
    metrics = _metrics(entities, relations, "X")
    assert metrics[C.METRIC_FOR] == 3 and metrics[C.METRIC_AGAINST] == 1


def test_unsupported_counterargument_counts_once_as_against():
    entities = [_entity("C", "entity.claim"), _entity("X", "entity.counterargument", text="bare objection")]
    metrics = _metrics(entities, [_rel("X", "C", "relation.contradicts")], "C")
    assert metrics[C.METRIC_AGAINST] == 1


def test_refutes_counts_like_contradicts_even_from_a_claim():
    entities = [_entity("C", "entity.claim"), _entity("D", "entity.claim", text="other claim"), _entity("q", pdf_path="/a.pdf")]
    refutes = _metrics(entities, [_rel("D", "C", "relation.refutes"), _rel("q", "C", "relation.refutes")], "C")
    contradicts = _metrics(entities, [_rel("D", "C", "relation.contradicts"), _rel("q", "C", "relation.contradicts")], "C")
    assert refutes[C.METRIC_AGAINST] == contradicts[C.METRIC_AGAINST] == 2
    assert refutes[C.METRIC_CONFIDENCE] == contradicts[C.METRIC_CONFIDENCE]


def test_hand_made_quotes_without_source_still_count():
    entities = [_entity("C", "entity.claim"), _entity("q", text="typed by hand")]
    metrics = _metrics(entities, [_rel("q", "C", "relation.supports")], "C")
    assert metrics[C.METRIC_FOR] == 1
    assert metrics[C.METRIC_SOURCES] == 0
    assert metrics[C.METRIC_BREAKDOWN]["unlinked"]["for"] == 1


def test_sources_are_unique_documents_across_for_and_against():
    entities = [_entity("C", "entity.claim")]
    relations = []
    for index in range(7):
        entities.append(_entity(f"q{index}", pdf_path=f"/docs/doc{index % 5}.pdf"))
        relations.append(_rel(f"q{index}", "C", "relation.supports" if index % 2 else "relation.contradicts"))
    metrics = _metrics(entities, relations, "C")
    assert metrics[C.METRIC_FOR] + metrics[C.METRIC_AGAINST] == 7
    assert metrics[C.METRIC_SOURCES] == 5
    rows = metrics[C.METRIC_BREAKDOWN]["sources"]
    assert sum(row["for"] + row["against"] for row in rows.values()) == 7


def test_evidence_reaching_by_two_paths_counts_once():
    entities = [_entity("C", "entity.claim"), _entity("R", "entity.reasoning", text="warrant"), _entity("q", pdf_path="/a.pdf")]
    relations = [_rel("q", "C", "relation.supports"), _rel("q", "R", "relation.supports"), _rel("R", "C", "relation.reasons")]
    assert _metrics(entities, relations, "C")[C.METRIC_FOR] == 1


def test_critiques_have_their_own_count_and_partial_weight():
    entities = [_entity("C", "entity.claim"), _entity("k", pdf_path="/a.pdf"), _entity("s", pdf_path="/b.pdf")]
    base = [_rel("s", "C", "relation.supports")]
    plain = _metrics(entities, base, "C")
    low = _metrics(entities, base + [_rel("k", "C", "relation.critiques", severity="low")], "C")
    high = _metrics(entities, base + [_rel("k", "C", "relation.critiques", severity="high")], "C")
    against = _metrics(entities, base + [_rel("k", "C", "relation.contradicts")], "C")
    assert low[C.METRIC_CRITIQUE] == 1 and low[C.METRIC_AGAINST] == 0
    assert plain[C.METRIC_CONFIDENCE] > low[C.METRIC_CONFIDENCE] > high[C.METRIC_CONFIDENCE] > against[C.METRIC_CONFIDENCE]
    assert C.severity_weight("medium") == 0.5


def test_similar_to_and_part_of_do_not_count():
    entities = [_entity("C", "entity.claim"), _entity("q", pdf_path="/a.pdf")]
    relations = [_rel("q", "C", "relation.similar_to"), _rel("q", "C", "relation.part_of")]
    metrics = _metrics(entities, relations, "C")
    assert metrics[C.METRIC_FOR] == metrics[C.METRIC_AGAINST] == 0


def test_cycles_terminate():
    entities = [_entity("A", "entity.claim"), _entity("B", "entity.claim"), _entity("q", pdf_path="/a.pdf")]
    relations = [_rel("A", "B", "relation.supports"), _rel("B", "A", "relation.supports"), _rel("q", "A", "relation.supports")]
    assert _metrics(entities, relations, "B")[C.METRIC_FOR] == 1


def test_tolerant_values():
    assert C.as_unit("high") == 0.9 and C.as_unit("") == 1.0 and C.as_unit("80%") == 0.8 and C.as_unit("junk", None) is None
    assert C.confidence_band(0.75) == "Strong" and C.confidence_band(0.5) == "Moderate" and C.confidence_band(0.1) == "Weak"


def test_workspace_analysis_uses_rollup_for_claim_and_counterargument():
    def node(nid, etype, quote="", note="", **extra):
        return NodeModel(nid, quote, note, "#ffffff", False, 0, 0, 100, 60, entity_type=etype, **extra)

    def edge(eid, source, target, rtype):
        return EdgeModel(id=eid, source=source, target=target, label="", color="#888888", weight=2, relation_type=rtype)

    nodes = [node("C", "entity.claim", note="Claim"), node("X", "entity.counterargument", note="Objection"),
             node("q", "entity.quote", quote="evidence", pdf_path="/docs/a.pdf", highlight_id="h1")]
    edges = [edge("e1", "X", "C", "relation.contradicts"), edge("e2", "q", "X", "relation.supports")]
    facts = GraphAnalysisService().analyze_workspace(WorkspaceModel(workspace_id=1, nodes=nodes, edges=edges))
    assert facts["C"].metrics[C.METRIC_AGAINST] == 1
    assert facts["C"].metrics[C.METRIC_SOURCES] == 1  # a highlight id is not a document
    assert facts["X"].metrics[C.METRIC_FOR] == 1


def test_two_thousand_node_board_is_fast():
    entities = [_entity(f"c{i}", "entity.claim") for i in range(400)]
    relations = []
    for i in range(1600):
        entities.append(_entity(f"q{i}", pdf_path=f"/d{i % 40}.pdf"))
        relations.append(_rel(f"q{i}", f"c{i % 400}", "relation.supports" if i % 3 else "relation.contradicts"))
    for i in range(1, 400):
        relations.append(_rel(f"c{i}", f"c{i - 1}", "relation.supports"))
    lookup = {e.id: e for e in entities}
    started = time.perf_counter()
    index = RollupIndex(relations, lookup.get, OntologyRegistry())
    for entity in entities:
        index.summarize(entity)
    elapsed = time.perf_counter() - started
    print(f"rollup 2000 nodes / {len(relations)} edges: {elapsed * 1000:.0f} ms")
    assert elapsed < 2.0
