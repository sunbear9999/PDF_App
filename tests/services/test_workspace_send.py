"""Ship 3 core: Intelligence records → workspace graph payloads, mention paging, entity picker pages."""
from core.models.intelligence_models import ArtifactRecord
from core.ontology.intelligence_mapping import argument_role_for, ontology_type_for
from core.ontology.registry import OntologyRegistry
from core.registries import build_default_workspace_node_type_registry
from core.services.intelligence.artifact_service import ArtifactService
from core.services.knowledge.workspace_send import WorkspaceSendService
from tests.services.intelligence.vector_fakes import Project, add_entity


def _row(pm, identity, kind, text, page=None, source="s1", **fields):
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id=identity, source_id=source, artifact_type=kind, storage_ref_type="test", storage_ref_id=identity,
        exact_text=text, locator={"page": page, "block_id": f"b{page}"} if page is not None else {}, **fields))


def _project(mentions=13):
    pm = Project(sources=("s1", "s2"))
    add_entity(pm, "ada", "Ada Lovelace", "PERSON", mentions=mentions)
    add_entity(pm, "rcv", "Ranked Choice Voting", "LAW", mentions=2)
    add_entity(pm, "fr", "French", "LANGUAGE", mentions=1)
    for i in range(mentions):
        source = "s1" if i % 2 else "s2"
        _row(pm, f"sent{i}", "sentence", f"Sentence {i} about Ada Lovelace.", page=i, source=source)
        _row(pm, f"m{i}", "entity_mention", "Ada Lovelace", page=i, source=source, parent_artifact_id="ada",
             metadata={"entity_type": "PERSON", "evidence_artifact_id": f"sent{i}"})
    for identity, parent in (("r0", "rcv"), ("f0", "fr")):
        _row(pm, identity, "entity_mention", "x", page=1, parent_artifact_id=parent, metadata={"entity_type": "LAW"})
    _row(pm, "arg1", "argument_unit", "Voting reform raises turnout.", page=3,
         metadata={"argument_role": "counterclaim", "evidence_artifact_id": "sent3"})
    service = WorkspaceSendService(ArtifactService(pm), OntologyRegistry(), build_default_workspace_node_type_registry())
    return pm, service


def test_mapping_table_types_records():
    assert ontology_type_for({"artifact_type": "entity", "metadata": {"entity_type": "PERSON"}}) == "entity.person_org"
    assert ontology_type_for({"artifact_type": "entity", "metadata": {"entity_type": "LANGUAGE"}}) == "entity.language"
    assert ontology_type_for({"artifact_type": "entity", "metadata": {"entity_type": "EVENT"}}) == "entity.timeline_event"
    assert ontology_type_for({"artifact_type": "entity", "metadata": {"entity_type": "LAW"}}) == "entity.concept"
    unit = {"artifact_type": "argument_unit", "metadata": {"argument_role": "counterclaim"}}
    assert ontology_type_for(unit) == "entity.claim" and argument_role_for(unit) == "counterargument"
    assert ontology_type_for({"artifact_type": "argument_unit", "metadata": {"argument_role": "methodology"}}) == "entity.method"


def test_mentions_page_ten_at_a_time_with_sentences_grouped_by_document():
    _pm, service = _project()
    first = service.mention_page("ada")
    assert len(first["items"]) == 10 and first["next_cursor"]
    sources = [item["source_id"] for item in first["items"]]
    assert sources == sorted(sources)  # grouped by document
    assert all(q["text"].startswith("Sentence ") and q["id"].startswith("preview:") for q in first["quotes"])
    assert all(q["source_title"] in {"s1.pdf", "s2.pdf"} for q in first["quotes"])
    second = service.mention_page("ada", cursor=first["next_cursor"])
    assert len(second["items"]) == 3 and not second["next_cursor"]
    seen = {item["artifact_id"] for item in first["items"]} | {item["artifact_id"] for item in second["items"]}
    assert len(seen) == 13


def test_send_with_evidence_connects_quotes_to_the_record():
    pm, service = _project()
    rows = [pm.db_intelligence.get_artifact("ada"), pm.db_intelligence.get_artifact("arg1")]
    graph = service.send_graph(rows, with_evidence=True)
    by_id = {node["id"]: node for node in graph["entities"]}
    assert by_id["ada"]["type"] == "entity.person_org" and by_id["ada"]["artifact_ref"]["artifact_id"] == "ada"
    assert by_id["arg1"]["type"] == "entity.claim" and by_id["arg1"]["argument_role"] == "counterargument"
    quotes = [node for node in graph["entities"] if node["type"] == "entity.quote"]
    assert len(quotes) == 4 and all(q["node_type_id"] == "workspace.node.quote" for q in quotes)
    links = {(rel["source"], rel["target"]): rel["type"] for rel in graph["relations"]}
    assert links[("sent3", "arg1")] == "relation.supports"
    assert sum(1 for (_s, target) in links if target == "ada") == 3
    assert {rel["type"] for rel in graph["relations"] if rel["target"] == "ada"} == {"relation.references"}


def test_sent_mention_reads_as_its_sentence():
    pm, service = _project()
    graph = service.send_graph([pm.db_intelligence.get_artifact("m4")])
    assert graph["entities"][0]["type"] == "entity.quote" and graph["entities"][0]["text"] == "Sentence 4 about Ada Lovelace."


def test_entity_page_searches_sorts_and_counts_types():
    _pm, service = _project()
    page = service.entity_page(order_by="mentions_desc")
    assert [row["artifact_id"] for row in page["items"]][:1] == ["ada"]
    assert page["facets"].get("PERSON") == 1 and page["facets"].get("LAW") == 1
    assert {row["ontology_type"] for row in page["items"]} >= {"entity.person_org", "entity.concept", "entity.language"}
    found = service.entity_page(text="French")
    assert [row["artifact_id"] for row in found["items"]] == ["fr"]
    only_law = service.entity_page(entity_types=["LAW"])
    assert [row["artifact_id"] for row in only_law["items"]] == ["rcv"]
