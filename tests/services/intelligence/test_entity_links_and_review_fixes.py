"""Entities 4.7 link hygiene, link explanations, review queues and group merges."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.entity_expression import EntityExpression, required_any
from core.models.intelligence_models import ArtifactRecord, EntityMention
from core.registries.intelligence_review_registry import ReviewIssueSpec
from core.services.intelligence import link_explanations
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.decision_queries import relation_queue
from core.services.intelligence.entities.relations import write_relations
from core.services.intelligence.entities.surfaces import complete
from core.services.intelligence.entity_extractor import normalize_key


def _m(surface, kind, sentence="s1", start=0):
    return EntityMention(surface, kind, sentence_id=sentence, char_start=start, char_end=start + len(surface),
                         normalized_key=normalize_key(surface, kind))


@pytest.fixture
def service():
    metadata = {}
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False),
                         get_metadata=lambda key, default=None: metadata.get(key, default),
                         set_metadata=lambda key, value: metadata.__setitem__(key, value))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    yield ArtifactService(pm)
    pm._conn.close()


def publish(service, identity, kind="entity", entity_type="PERSON", **kwargs):
    defaults = {"exact_text": identity, "metadata": {"entity_type": entity_type}, "normalized_key": identity}
    defaults.update(kwargs)
    service.db.upsert_artifact(ArtifactRecord(artifact_id=identity, source_id="s", artifact_type=kind, **defaults))


def test_a_name_without_letters_is_never_matched_elsewhere():
    rows = [{"storage_ref_id": "s2", "exact_text": "See note 1, and 1 again.", "metadata": {"block_type": "paragraph"}}]
    added = complete([_m("1%", "METRIC")], rows, {"s2": EntityMention("", "METRIC", sentence_id="s2")})[1:]
    assert added == []


def test_co_occurrence_skips_measures_and_records_reasons():
    calls = []
    service = SimpleNamespace(link_artifacts=lambda *args, **kwargs: calls.append((args, kwargs)))
    mentions = [_m("Pedro Couoh", "PERSON"), _m("Ixil Council", "ORG"), _m("27 percent", "METRIC"), _m("1700", "DATE")]
    ids = {(m.entity_type, m.normalized_key): f"id:{m.surface_text}" for m in mentions}
    write_relations(service, mentions, ids, [{"storage_ref_id": "s1", "artifact_id": "sent",
                                              "exact_text": "Pedro Couoh of the Ixil Council paid 27 percent in 1700."}])
    linked = {arg for args, _ in calls for arg in args[:2]}
    assert linked == {"id:Pedro Couoh", "id:Ixil Council"}
    by_type = {args[2]: kwargs["metadata"]["reason"] for args, kwargs in calls}
    assert by_type["co_occurs_with"]["rule"] == "same_sentence"
    assert set(by_type["co_occurs_with"]["surfaces"]) == {"Pedro Couoh", "Ixil Council"}
    assert by_type["affiliation_candidate"]["cue_text"] == "of"


def test_explanations_say_why_and_admit_when_the_reason_was_not_recorded():
    first, second = {"exact_text": "Patch"}, {"exact_text": "Farriss"}
    recorded = link_explanations.explain({"edge_type": "co_occurs_with", "metadata": {"reason": {"rule": "same_sentence"}}}, first, second)
    assert "“Patch” and “Farriss” are named in the same sentence" in recorded and "not recorded" not in recorded
    older = link_explanations.explain({"edge_type": "co_occurs_with", "metadata": {}}, first, second)
    assert "not recorded" in older
    cue = link_explanations.explain({"edge_type": "affiliation_candidate", "metadata": {"reason": {"cue_text": "of"}}}, first, second)
    assert "“of”" in cue


def test_plugins_explain_their_own_links_and_are_removed_on_unload():
    link_explanations.register_explainer("cures", lambda meta, a, b: f"{a} cures {b}", plugin_id="med")
    assert link_explanations.explain({"edge_type": "cures"}, {"exact_text": "X"}, {"exact_text": "Y"}) == "“X” cures “Y”"
    link_explanations.remove_by_plugin("med")
    assert "recorded “cures” link" in link_explanations.explain({"edge_type": "cures"}, {"exact_text": "X"}, {"exact_text": "Y"})


def _assertion(service, source, target, edge_type="co_occurs_with", evidence="sent"):
    service.link_artifacts(source, target, edge_type, confidence=0.6, metadata={"reason": {"rule": "same_sentence"}},
                           evidence_artifact_ids=[evidence], producer_version="2.1")
    return service.db._conn.execute("SELECT assertion_id FROM intelligence_edge_assertions WHERE source_artifact_id=? "
                                    "AND target_artifact_id=? AND edge_type=?", (source, target, edge_type)).fetchone()[0]


def test_relation_preview_explains_and_shows_an_example_sentence_for_each_entity(service):
    publish(service, "sent", "sentence", exact_text="Patch and Farriss both studied Yucatan.")
    publish(service, "patch", exact_text="Patch")
    publish(service, "farriss", exact_text="Farriss")
    publish(service, "m1", "entity_mention", parent_artifact_id="patch", metadata={"evidence_artifact_id": "sent"})
    identity = _assertion(service, "farriss", "patch")
    preview = service.prepare_review_decision(identity, "relation_verify")
    assert "named in the same sentence" in preview["explanation"]
    assert preview["target_context"]["artifact_id"] == "sent"


def test_relation_queue_holds_passage_links_and_leaves_entity_links_to_connection_review(service):
    for identity in ("sent", "u1", "u2", "u3"):
        publish(service, identity, "sentence")
    for identity, kind in (("p", "PERSON"), ("o", "ORG")):
        publish(service, identity, entity_type=kind)
    _assertion(service, "p", "o", "affiliation_candidate")          # entity link: Review connections
    _assertion(service, "u1", "u2", "co_occurs_with")               # observation
    _assertion(service, "u1", "u3", "links_to")                     # reading link
    proposal = _assertion(service, "u2", "u3", "supports")
    spec = ReviewIssueSpec("relations", "Relation proposals", "", resource_kind="assertion")
    row, count = relation_queue(service, spec, "", [])
    assert count == 1 and row["assertion_id"] == proposal
    assert service.next_connection()["remaining"] == 1


def test_required_any_is_sound_for_boolean_filters():
    a, b = EntityExpression("entity", "a"), EntityExpression("entity", "b")
    assert required_any(a) == {"a"}
    assert required_any(EntityExpression("or", children=(a, b))) == {"a", "b"}
    assert required_any(EntityExpression("and", children=(a, b))) in ({"a"}, {"b"})
    assert required_any(EntityExpression("not", children=(a,))) is None
    assert required_any(EntityExpression("or", children=(a, EntityExpression("not", children=(b,))))) is None
    assert required_any(EntityExpression("and", children=(a, EntityExpression("not", children=(b,))))) == {"a"}


def test_group_merge_is_one_decision_with_one_undo(service):
    for identity in ("spain", "new_spain", "espana"):
        publish(service, identity, entity_type="LOCATION")
        publish(service, "m_" + identity, "entity_mention", parent_artifact_id=identity)
    result = service.merge_entity_group(["new_spain", "espana", "spain"], "spain")
    assert result["merged"] == 2 and result["moved_mentions"] == 2
    assert {service.db.get_artifact("m_" + i)["parent_artifact_id"] for i in ("spain", "new_spain", "espana")} == {"spain"}
    service.undo_entity_merges("spain", json.loads(json.dumps(result["receipt"])))
    assert service.db.get_artifact("m_espana")["parent_artifact_id"] == "espana"
    assert service.db.get_artifact("m_new_spain")["parent_artifact_id"] == "new_spain"
    assert service.db.resolve_entity_alias("LOCATION", "espana") is None


def test_group_merge_refusal_changes_nothing(service):
    for identity in ("a", "b", "c"):
        publish(service, identity)
        publish(service, "m_" + identity, "entity_mention", parent_artifact_id=identity)
    service.never_merge_entities("b", "a")
    with pytest.raises(ValueError, match="Never merge"):
        service.merge_entity_group(["c", "b"], "a")
    assert service.db.get_artifact("m_c")["parent_artifact_id"] == "c"


def test_a_selected_mention_brings_its_whole_sentence(service):
    from core.services.intelligence.artifact_review_queries import editor_context
    publish(service, "sent", "sentence", exact_text="In 1562 Landa questioned the lords of Mani.",
            locator={"block_id": "b1", "char_start": 100, "page": 41})
    publish(service, "landa", exact_text="Landa")
    publish(service, "m1", "entity_mention", exact_text="Landa", parent_artifact_id="landa",
            metadata={"evidence_artifact_id": "sent"}, locator={"block_id": "b1", "char_start": 108, "page": 41})
    publish(service, "m2", "entity_mention", exact_text="Mani", parent_artifact_id="landa",
            metadata={"evidence_artifact_id": "sent"}, locator={"block_id": "b2", "char_start": 3})
    first = editor_context(service, service.db.get_artifact("m1"))["mention_sentence"]
    assert first["text"][first["start"]:first["end"]] == "Landa" and first["page"] == 41
    other = editor_context(service, service.db.get_artifact("m2"))["mention_sentence"]   # another block: found by text
    assert other["text"][other["start"]:other["end"]] == "Mani"
    assert "mention_sentence" not in editor_context(service, service.db.get_artifact("landa"))


def test_mention_rows_get_a_one_line_snippet_of_their_sentence(service):
    from core.db.mention_snippets import SNIPPET_SIDE, attach, snippet
    long = "x" * 100 + " then Landa\nquestioned them " + "y" * 100
    text = snippet(long, (long.index("Landa"), long.index("Landa") + 5))
    assert text.startswith("…") and text.endswith("…") and "Landa questioned" in text
    assert len(text) <= 2 * SNIPPET_SIDE + 5 + 4
    publish(service, "sent", "sentence", exact_text="In 1562 Landa questioned the lords.", locator={"block_id": "b", "char_start": 0})
    mentions = [{"exact_text": "Landa", "metadata": {"evidence_artifact_id": "sent"}, "locator": {"block_id": "b", "char_start": 8}},
                {"exact_text": "Landa", "metadata": {}}]
    attach(service.db, mentions)
    assert mentions[0]["context_snippet"] == "In 1562 Landa questioned the lords." and "context_snippet" not in mentions[1]
