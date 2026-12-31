"""One document counts once, however its cards record it; corroboration is separate from strength."""
import pytest

from core.models.workspace_models import EdgeModel, NodeModel, WorkspaceModel
from core.ontology import rollup_contract as C
from core.ontology.source_identity import path_aliases, source_key
from core.project_manager import ProjectManager
from core.services.knowledge import board_health
from core.services.knowledge.graph_analysis_service import GraphAnalysisService

PAPER, OTHER = "/docs/paper.pdf", "/docs/other.pdf"
PAPER_ID, OTHER_ID = "source:paper", "source:other"


def card(node_id, kind="quote", path=None, source=None, **props):
    return NodeModel(node_id, "words" if kind == "quote" else "", node_id, "#ffffff", False, 0, 0, 100, 60,
                     entity_type=f"entity.{kind}", pdf_path=path, source_id=source, entity_properties=props)


def link(source, target, kind="supports", **props):
    return EdgeModel(id=f"{source}>{target}:{kind}", source=source, target=target, label="", color="#888888", weight=2,
                     relation_type=f"relation.{kind}", relation_properties=props)


def facts(nodes, edges):
    return {key: fact.metrics for key, fact in
            GraphAnalysisService().analyze_workspace(WorkspaceModel(1, nodes=nodes, edges=edges)).items()}


def counts(metrics):
    return metrics[C.METRIC_SOURCES], metrics[C.METRIC_SUPPORTING_SOURCES]


def example_board():
    """The shape of the urban trees board: one question, one claim, one paper recorded in two ways."""
    nodes = [card("Q", "question"), card("C", "claim"),
             card("chart", "chart", canonical_source_id=PAPER_ID, source_path=PAPER)]
    nodes += [card(f"q{i}", path=PAPER, source=PAPER_ID) for i in range(6)]
    edges = [link("C", "Q", "answers"), link("chart", "C")]
    edges += [link(f"q{i}", "C", "supports" if i < 3 else "critiques") for i in range(6)]
    return nodes, edges


def test_quotes_and_a_chart_of_one_paper_are_one_source_everywhere():
    result = facts(*example_board())
    assert counts(result["C"]) == (1, 1) and result["Q"][C.METRIC_SOURCES] == 1
    assert (result["C"][C.METRIC_FOR], result["C"][C.METRIC_CRITIQUE]) == (4, 3)
    assert result["C"][C.METRIC_SUGGESTED_STATUS] == "supported"


@pytest.mark.parametrize("cards", [
    [dict(path=PAPER), dict(path=PAPER, source=PAPER_ID)],                                   # old quote, new quote
    [dict(path=PAPER), dict(canonical_source_id=PAPER_ID, source_path=PAPER)],               # old quote, chart
    [dict(source=PAPER_ID), dict(artifact_ref={"source_id": PAPER_ID})],                     # inbox, reference
    [dict(path="/moved/paper.pdf", source=PAPER_ID), dict(path=PAPER, source=PAPER_ID)],     # recorded before a move
    [dict(path=PAPER, source="abc"), dict(path=PAPER, canonical_source_id="abc")],           # a plugin's own ids
    [dict(path=PAPER, source_id=""), dict(source=PAPER_ID, path=PAPER, source_id="")],       # blank defaults
])
def test_every_way_of_recording_a_document_gives_one_source(cards):
    nodes = [card("C", "claim")] + [card(f"q{i}", **values) for i, values in enumerate(cards)]
    for order in (nodes, nodes[::-1]):
        assert counts(facts(order, [link(f"q{i}", "C") for i in range(len(cards))])["C"]) == (1, 1)


def test_two_papers_are_two_sources_and_duplicate_links_change_nothing():
    nodes = [card("C", "claim"), card("a", path=PAPER, source=PAPER_ID), card("b", path=OTHER, source=OTHER_ID)]
    edges = [link("a", "C"), link("b", "C")]
    assert counts(facts(nodes, edges)["C"]) == (2, 2)
    doubled = edges + [EdgeModel(id="again", source="a", target="C", label="", color="#888888", weight=2,
                                 relation_type="relation.supports")]
    assert facts(nodes, doubled)["C"][C.METRIC_FOR] == 2 and counts(facts(nodes, doubled)["C"]) == (2, 2)


def test_deleting_disconnecting_or_resourcing_evidence_updates_the_count():
    nodes = [card("C", "claim"), card("a", path=PAPER, source=PAPER_ID), card("b", path=OTHER, source=OTHER_ID)]
    edges = [link("a", "C"), link("b", "C")]
    assert counts(facts(nodes, edges[:1])["C"]) == (1, 1)      # disconnected
    assert counts(facts(nodes[:2], edges)["C"]) == (1, 1)      # card deleted, its link left behind
    nodes[2] = card("b", path=PAPER, source=PAPER_ID)          # turned out to be the same paper
    assert counts(facts(nodes, edges)["C"]) == (1, 1)


def test_evidence_without_a_source_never_corroborates():
    nodes = [card("C", "claim"), card("a", path=PAPER, source=PAPER_ID), card("typed"), card("typed2")]
    metrics = facts(nodes, [link(name, "C") for name in ("a", "typed", "typed2")])["C"]
    assert metrics[C.METRIC_FOR] == 3 and counts(metrics) == (1, 1) and metrics[C.METRIC_SUGGESTED_STATUS] == "supported"


def test_ten_findings_of_one_paper_are_strong_but_never_settled():
    nodes = [card("C", "claim")] + [card(f"q{i}", path=PAPER, source=PAPER_ID) for i in range(10)]
    metrics = facts(nodes, [link(f"q{i}", "C") for i in range(10)])["C"]
    assert metrics[C.METRIC_CONFIDENCE_BAND] == "Strong"  # strength is not capped
    assert metrics[C.METRIC_SUGGESTED_STATUS] == "supported"


@pytest.mark.parametrize("second,expected", [("supports", "settled"), ("critiques", "supported")])
def test_only_a_second_supporting_paper_can_settle_a_claim(second, expected):
    nodes = [card("C", "claim"), card("a", path=PAPER, source=PAPER_ID), card("a2", path=PAPER, source=PAPER_ID),
             card("b", path=OTHER, source=OTHER_ID)]
    metrics = facts(nodes, [link("a", "C"), link("a2", "C"), link("b", "C", second, severity="low")])["C"]
    assert metrics[C.METRIC_CONFIDENCE] >= C.SETTLED_CONFIDENCE
    assert metrics[C.METRIC_SOURCES] == 2 and metrics[C.METRIC_SUGGESTED_STATUS] == expected


def test_a_claim_supported_through_another_claim_keeps_the_papers_apart():
    nodes = [card("C", "claim"), card("D", "claim"), card("a", path=PAPER), card("chart", "chart", canonical_source_id=PAPER_ID,
             source_path=PAPER), card("b", path=OTHER, source=OTHER_ID)]
    metrics = facts(nodes, [link("D", "C"), link("a", "D"), link("chart", "D"), link("b", "C")])["C"]
    assert metrics[C.METRIC_FOR] == 3 and counts(metrics) == (2, 2)


def test_used_by_finds_the_source_card_by_id_or_path():
    nodes = [card("C", "claim"), card("D", "claim"), card("a", path=PAPER), card("b", source=PAPER_ID, path=PAPER),
             card("src", "source", canonical_source_id=PAPER_ID, source_path=PAPER)]
    assert facts(nodes, [link("a", "C"), link("b", "D")])["src"][C.METRIC_USED_BY] == 2
    assert facts(nodes, [link("a", "C")])["src"][C.METRIC_USED_BY] == 1  # only a path is known on the claim's side


def test_a_highlight_id_is_not_a_document_and_card_order_does_not_matter():
    entity = GraphAnalysisService()._entity_from_node(card("a", path=PAPER, source="LinkedNote|1"))
    assert source_key(entity).startswith("path:")
    known = [GraphAnalysisService()._entity_from_node(card(str(i), path=PAPER, source=value))
             for i, value in enumerate(("source:b", "source:a"))]
    assert set(path_aliases(known).values()) == set(path_aliases(known[::-1]).values()) == {"source:a"}


def test_board_health_agrees_with_the_card_about_backing():
    nodes, edges = [card("C", "claim"), card("a", path=PAPER), card("b", path=OTHER)], [link("a", "C"), link("b", "C", "critiques")]
    metrics = facts(nodes, edges)["C"]
    row = {"id": "C", "entity_type": "entity.claim", "label": "C", "properties": {}, "metrics": metrics, "state": {}}
    issues = [group["issues"] for group in board_health.check_board([row], []) if group["key"] == "sources"][0]
    assert [issue["detail"] for issue in issues] == ["Only one source backs this claim."]


def test_count_survives_saving_reopening_and_moving_the_file(tmp_path):
    import fitz
    document = fitz.open()
    document.new_page().insert_text((72, 72), "Trees cool streets.")
    first, second = str(tmp_path / "paper.pdf"), str(tmp_path / "renamed.pdf")
    document.save(first)
    document.close()
    project = str(tmp_path / "p.pdfproj")
    pm = ProjectManager()
    try:
        assert pm.create_project(project) is not False
        pm.add_pdf(first)
        identity = pm.get_source_entity_by_path(first).id
        nodes = [card("C", "claim"), card("a", path=first, source=identity), card("old", path=first),
                 card("chart", "chart", canonical_source_id=identity, source_path=first)]
        pm.sync_workspace(WorkspaceModel(1, nodes=nodes, edges=[link(name, "C") for name in ("a", "old", "chart")]))
        assert pm.rename_source(first, second) is not False
    finally:
        pm._conn.close()
    again = ProjectManager()
    try:
        again.load_project(project)
        metrics = GraphAnalysisService().analyze_workspace(again.get_workspace_data(1))["C"].metrics
        assert metrics[C.METRIC_FOR] == 3 and counts(metrics) == (1, 1)
    finally:
        again._conn.close()
