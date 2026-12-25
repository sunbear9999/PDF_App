import sqlite3

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.artifact_service import ArtifactService


class Project:
    def __init__(self):
        self._conn = sqlite3.connect(":memory:")
        self.db_intelligence = IntelligenceDB(self)
        self.db_intelligence.init_tables()


def test_typed_artifact_edit_persists_role_text_and_metadata_through_rerun():
    pm = Project()
    service = ArtifactService(project_manager=pm)
    record = ArtifactRecord(
        artifact_id="sentence:1", source_id="s1", artifact_type="sentence",
        storage_ref_type="sentences", storage_ref_id="1",
        exact_text="The original claim.", locator={"page": 1},
        metadata={"class_label": "claim", "confirmed": False},
    )
    pm.db_intelligence.upsert_artifact(record)
    revised = service.revise_artifact_fields("sentence:1", {
        "exact_text": "A corrected observation.",
        "confidence": 0.85,
        "metadata": {"class_label": "evidence", "confirmed": True},
    })
    assert revised["review_state"] == "corrected"
    assert revised["metadata"]["class_label"] == "evidence"
    assert revised["confidence"] == 0.85
    assert revised["revision"] == 2
    pm.db_intelligence.upsert_artifact(record)
    assert pm.db_intelligence.get_artifact("sentence:1")["exact_text"] == "A corrected observation."
    assert pm.db_intelligence.search_artifacts("observation")[0]["artifact_id"] == "sentence:1"
    proposals = service.get_reprocessing_proposals("sentence:1")
    assert len(proposals) == 1
    assert proposals[0]["proposal"]["exact_text"] == "The original claim."


def test_edit_schema_rejects_invalid_values_and_gates_provenance():
    pm = Project()
    service = ArtifactService(project_manager=pm)
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="a1", source_id="s1", artifact_type="argument_unit",
        exact_text="A statement", locator={"page": 3},
        metadata={"argument_role": "claim"},
    ))
    with pytest.raises(ValueError, match="Invalid argument_role"):
        service.revise_artifact_fields("a1", {"metadata": {"argument_role": "banana"}})
    with pytest.raises(ValueError, match="Confidence"):
        service.revise_artifact_fields("a1", {"confidence": 1.4})
    with pytest.raises(ValueError, match="Invalid artifact_type"):
        service.revise_artifact_fields("a1", {"artifact_type": "banana"})
    with pytest.raises(ValueError, match="Invalid status"):
        service.revise_artifact_fields("a1", {"status": "running"})
    with pytest.raises(ValueError, match="provenance"):
        service.revise_artifact_fields("a1", {"locator": {"page": 4}})
    changed = service.revise_artifact_fields(
        "a1", {"locator": {"page": 4}}, provenance_confirmed=True
    )
    assert changed["locator"]["page"] == 4
    with pytest.raises(ValueError, match="locator.page"):
        service.revise_artifact_fields(
            "a1", {"locator": {"page": -1}}, provenance_confirmed=True
        )
    assert pm.db_intelligence.list_artifact_revisions("a1")[0]["snapshot"]["locator"]["page"] == 4


def test_artifact_identity_is_not_editable():
    pm = Project()
    service = ArtifactService(project_manager=pm)
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="a1", source_id="s1", artifact_type="sentence",
        exact_text="Text",
    ))
    with pytest.raises(ValueError, match="cannot be edited"):
        service.revise_artifact_fields("a1", {"artifact_id": "a2"})


def test_citation_reassignment_survives_matcher_rerun():
    pm = Project()
    service = ArtifactService(project_manager=pm)
    for artifact_id, artifact_type in (
        ("cite", "in_text_citation"), ("entry-a", "citation_entry"),
        ("entry-b", "citation_entry"),
    ):
        pm.db_intelligence.upsert_artifact(ArtifactRecord(
            artifact_id=artifact_id, source_id="s1", artifact_type=artifact_type,
            exact_text=artifact_id, metadata={"stage": "citations"},
        ))
    service.link_artifacts("cite", "entry-a", "cites", confidence=0.8,
                           created_by="citation_matcher",
                           evidence_artifact_ids=["cite"], producer_version="1.0")
    revised = service.assign_citation("cite", "entry-b")
    assert revised["metadata"]["assigned_bibliography_artifact_id"] == "entry-b"
    assert service.citation_assignments("s1")["cite"] == "entry-b"
    assert {edge["target_artifact_id"] for edge in
            service.get_related_artifacts("cite")["edges"]} == {"entry-b"}
    from core.services.intelligence.citation_graph_service import CitationGraphService
    graph = CitationGraphService(pm, service).build({
        "id": "s1", "path": "/synthetic/source.pdf", "source_type": "pdf",
    })
    assert any(relation["source"] == "entry-b" and relation["target"] == "cite"
               for relation in graph["relations"])
    assert not any(relation["source"] == "entry-a" and relation["target"] == "cite"
                   for relation in graph["relations"])
    assert revised["review_state"] == "corrected"
    first = next(edge for edge in pm.db_intelligence.list_edges("cite")
                 if edge["target_artifact_id"] == "entry-a")
    assert all(item["review_state"] == "rejected" for item in first["assertions"])
    second = next(edge for edge in pm.db_intelligence.list_edges("cite")
                  if edge["target_artifact_id"] == "entry-b")
    assert any(item["review_state"] == "verified" for item in second["assertions"])
    service.link_artifacts("cite", "entry-a", "cites", confidence=0.8,
                           created_by="citation_matcher",
                           evidence_artifact_ids=["cite"], producer_version="1.0")
    assert all(item["review_state"] == "rejected" for item in
               pm.db_intelligence.list_edge_assertions(first["edge_id"]))
    service.assign_citation("cite", None)
    assert pm.db_intelligence.get_artifact("cite")["metadata"]["unresolved"] is True
    assert service.citation_assignments("s1")["cite"] is None
    original = pm.db_intelligence.get_artifact("cite")["exact_text"]
    with pytest.raises(ValueError, match="bibliography entry"):
        service.apply_artifact_edit(
            "cite", {"exact_text": "Changed before failed assignment"},
            citation_changed=True, citation_target="missing",
        )
    assert pm.db_intelligence.get_artifact("cite")["exact_text"] == original


def test_classifier_requires_explicit_opposition_and_keeps_statistics_as_evidence():
    from core.services.intelligence.sentence_classifier_service import SentenceClassifierService

    classifier = SentenceClassifierService(model_dir="/definitely/missing")
    rows = classifier.classify([
        "In contrast, 63 percent of respondents preferred ranked choice voting.",
        "The study reported 73 percent support among 800 voters.",
        "The authors refute the claim that turnout always rises.",
    ])
    assert [row["label"] for row in rows] == ["evidence", "evidence", "counterclaim"]


def test_nested_metadata_keeps_existing_field_types():
    pm = Project()
    service = ArtifactService(project_manager=pm)
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="a1", source_id="s1", artifact_type="sentence",
        metadata={"details": {"count": 3}, "tags": ["one"]},
    ))
    with pytest.raises(ValueError, match="metadata.details.count"):
        service.revise_artifact_fields("a1", {
            "metadata": {"details": {"count": "three"}, "tags": ["one"]},
        })
    with pytest.raises(ValueError, match="metadata.tags"):
        service.revise_artifact_fields("a1", {
            "metadata": {"details": {"count": 3}, "tags": [4]},
        })


def test_graph_projection_does_not_resurrect_rejected_edge_metadata():
    from core.services.intelligence.deterministic_graph_analysis_service import (
        DeterministicGraphAnalysisService,
    )

    pm = Project()
    service = ArtifactService(project_manager=pm)
    for artifact_id in ("a", "b"):
        pm.db_intelligence.upsert_artifact(ArtifactRecord(
            artifact_id=artifact_id, source_id="s1", artifact_type="sentence",
            exact_text=artifact_id, metadata={"argument_role": "claim"},
        ))
    edge_id = service.link_artifacts(
        "a", "b", "supports", confidence=0.6,
        evidence_artifact_ids=["a"], metadata={"evidence_artifact_ids": ["a"]},
    )
    graph = DeterministicGraphAnalysisService(
        project_manager=pm, artifact_service=service
    )
    before = graph._edges({"a", "b"})
    assert len(before) == 1 and before[0]["suggested"]
    for assertion in pm.db_intelligence.list_edge_assertions(edge_id):
        service.set_edge_assertion_review_state(assertion["assertion_id"], "rejected")
    assert graph._edges({"a", "b"}) == []


def test_reviewed_argument_role_override_remains_eligible_for_retrieval():
    from core.services.intelligence.artifact_eligibility import is_current_artifact

    pm = Project()
    service = ArtifactService(project_manager=pm)
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="sentence:1", source_id="s1", artifact_type="sentence",
        exact_text="73 percent supported the proposal.",
        metadata={"class_label": "claim"},
    ))
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="unit:1", source_id="s1", artifact_type="argument_unit",
        parent_artifact_id="sentence:1",
        exact_text="73 percent supported the proposal.",
        metadata={"argument_role": "claim"},
    ))
    revised = service.revise_artifact_fields("unit:1", {
        "metadata": {"argument_role": "evidence"},
    })
    assert is_current_artifact(pm.db_intelligence, revised)
    assert pm.db_intelligence.get_stage_statuses("s1")["graph_seeds"]["status"] == "stale"


def test_legacy_artifact_table_migrates_before_new_indexes():
    from core.db.intelligence_db import _SCHEMA_SQL

    old = _SCHEMA_SQL.split("CREATE TABLE IF NOT EXISTS intelligence_artifacts (")[1].split(");", 1)[0]
    old = "CREATE TABLE intelligence_artifacts (" + old + ");"
    for field in ("normalized_key", "review_state", "revision",
                  "supersedes_artifact_id", "payload_hash"):
        old = "\n".join(line for line in old.splitlines()
                        if not line.strip().startswith(field + " "))
    conn = sqlite3.connect(":memory:")
    conn.execute(old)
    pm = type("OldProject", (), {"_conn": conn})()
    db = IntelligenceDB(pm)
    db.init_tables()
    columns = {row[1] for row in conn.execute("PRAGMA table_info(intelligence_artifacts)")}
    assert {"normalized_key", "review_state", "revision", "payload_hash"} <= columns
    assert conn.execute("SELECT name FROM sqlite_master WHERE name='intelligence_artifact_proposals'").fetchone()


def test_date_reprocessing_keeps_stable_ids_and_retires_removed_mentions():
    from core.models.extraction_models import ExtractedDate, SourceLocation

    class DateProject(Project):
        def list_sources(self, include_removed=False):
            return [{"id": "s1", "path": "/synthetic/a.pdf", "source_type": "pdf"}]

    class Dates:
        rows = [ExtractedDate(
            "date:1", "s1", "1999", "1999",
            location=SourceLocation(doc_id="s1", page_num=1, block_id="b1"),
        )]

        def get_dates(self, _source):
            return self.rows

    pm = DateProject()
    dates = Dates()
    service = ArtifactService(pm, dates)
    first = service.sync_extraction_artifacts("s1", stages=["dates"])
    second = service.sync_extraction_artifacts("s1", stages=["dates"])
    assert first == second
    assert pm.db_intelligence.get_artifact(first[0])["status"] == "complete"
    dates.rows = []
    service.sync_extraction_artifacts("s1", stages=["dates"])
    assert pm.db_intelligence.get_artifact(first[0])["status"] == "superseded"


def test_manual_citation_assignment_survives_full_extraction_rebuild():
    from core.models.extraction_models import DocumentBlock
    from core.services.extraction.bibliography_extraction_service import BibliographyExtractionService
    from core.services.extraction.citation_extraction_service import CitationExtractionService
    from core.services.extraction.citation_matcher import CitationMatcher

    class CitationProject(Project):
        def list_sources(self, include_removed=False):
            return [{"id": "s1", "path": "/synthetic/a.pdf", "source_type": "pdf"}]

    blocks = [
        DocumentBlock("body", "s1", 1, "paragraph", "Previous work [1] supports this.", ""),
        DocumentBlock("bib1", "s1", 3, "bibliography", "[1] Smith, J. (2020). First study.", ""),
        DocumentBlock("bib2", "s1", 3, "bibliography", "[2] Jones, A. (2021). Second study.", ""),
    ]
    extractor = CitationExtractionService(BibliographyExtractionService(), CitationMatcher())

    class Index:
        def get_citation_index(self, _source):
            return extractor.build_citation_index("s1", blocks)

    pm = CitationProject()
    service = ArtifactService(pm, Index())
    service.sync_extraction_artifacts("s1", stages=["citations"])
    cite = pm.db_intelligence.list_artifacts(source_id="s1", artifact_type="in_text_citation")[0]
    assert cite["exact_text"] == "[1]"
    assert cite["metadata"]["context_text"] == blocks[0].exact_text
    assert cite["extractor_version"] == "2.1"
    assert cite["metadata"]["producer"]["producer_version"] == "2.1"
    entries = pm.db_intelligence.list_artifacts(source_id="s1", artifact_type="citation_entry")
    alternative = next(entry for entry in entries if (entry.get("metadata") or {}).get("reference_number") == "2")
    service.assign_citation(cite["artifact_id"], alternative["artifact_id"])
    service.sync_extraction_artifacts("s1", stages=["citations"])
    assert service.citation_assignments("s1")[cite["artifact_id"]] == alternative["artifact_id"]
    assert pm.db_intelligence.get_artifact(cite["artifact_id"])["review_state"] == "corrected"
    assert len(pm.db_intelligence.list_artifacts(source_id="s1", artifact_type="in_text_citation", status="complete")) == 1


def test_reviewed_relation_promotes_matching_graph_candidate():
    from core.services.intelligence.grounded_argument_graph_service import (
        GroundedArgumentGraphService,
    )

    rows = [
        {"artifact_id": "claim", "artifact_type": "argument_unit", "source_id": "s1",
         "exact_text": "The proposed policy significantly improves voter turnout across local elections.",
         "metadata": {"argument_role": "claim"}},
        {"artifact_id": "reason", "artifact_type": "argument_unit", "source_id": "s1",
         "exact_text": "Because ballot rankings retain lower preferences, more voters can express meaningful choices.",
         "metadata": {"argument_role": "reasoning"}},
    ]
    graph = GroundedArgumentGraphService().build(
        rows, [{"source_artifact_id": "reason", "target_artifact_id": "claim",
                "edge_type": "reasons", "evidence_ids": ["reason"], "verified": True}],
        mode_id="argument_map", contract={},
    )
    assert any(relation["grounding"] == "reviewed_assertion"
               and relation["suggested"] is False
               for relation in graph["relations"])
    assert graph["quality"]["reviewed_relation_count"] >= 1


def test_corrected_date_updates_fast_timeline_projection():
    from core.services.intelligence.deterministic_graph_analysis_service import (
        DeterministicGraphAnalysisService,
    )

    pm = Project()
    service = ArtifactService(project_manager=pm)
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="date:1", source_id="s1", artifact_type="date_mention",
        exact_text="The election was in 1999.", normalized_text="",
        metadata={"exact_text": "in 1999", "certainty": "ambiguous", "timeline_eligible": True},
    ))
    graph = DeterministicGraphAnalysisService(pm, service)
    before = graph.run(mode_id="timeline", source_ids=["s1"],
                       params={"baseline_only": True, "event_filters": {"include_unresolved": True}}, persist=False)
    assert before.output["timeline"][0]["precision"] == "unresolved"
    service.revise_artifact_fields("date:1", {
        "metadata": {"exact_text": "in 1999", "certainty": "confirmed", "timeline_eligible": True,
                     "normalized_date": "1999"},
    })
    after = graph.run(mode_id="timeline", source_ids=["s1"],
                      params={"baseline_only": True, "event_filters": {"include_unresolved": True}}, persist=False)
    assert after.output["timeline"][0]["date"] == "1999"
    assert after.output["timeline"][0]["precision"] == "year"


def test_ambiguous_citation_is_reviewable_without_automatic_assignment():
    from core.models.extraction_models import DocumentBlock
    from core.services.extraction.bibliography_extraction_service import BibliographyExtractionService
    from core.services.extraction.citation_extraction_service import CitationExtractionService
    from core.services.extraction.citation_matcher import CitationMatcher

    class CitationProject(Project):
        def list_sources(self, include_removed=False):
            return [{"id": "s1", "path": "/synthetic/a.pdf", "source_type": "pdf"}]

    blocks = [
        DocumentBlock("body", "s1", 1, "paragraph", "Work by Smith (2020) applies.", ""),
        DocumentBlock("bib1", "s1", 3, "bibliography", "Smith, J. (2020a). First study.", ""),
        DocumentBlock("bib2", "s1", 3, "bibliography", "Smith, J. (2020b). Second study.", ""),
    ]
    extractor = CitationExtractionService(BibliographyExtractionService(), CitationMatcher())
    index = extractor.build_citation_index("s1", blocks)
    assert index.ambiguous_match_ids
    assert set(index.unmatched_bib_entry_ids) == {entry.entry_id for entry in index.bibliography_entries}
    assert not index.entry_page_index
    pm = CitationProject()
    service = ArtifactService(pm, type("Index", (), {"get_citation_index": lambda _, _source: index})())
    service.sync_extraction_artifacts("s1", stages=["citations"])
    cite = pm.db_intelligence.list_artifacts(source_id="s1", artifact_type="in_text_citation")[0]
    assert cite["metadata"]["unresolved"]
    assert len(cite["metadata"]["matching_candidates"]) == 2
    assert cite["metadata"]["resolution"][0]["state"] == "ambiguous"
    assert len(cite["metadata"]["resolution"][0]["candidate_artifact_ids"]) == 2
    assert not service.citation_assignments("s1").get(cite["artifact_id"])
    entries = pm.db_intelligence.list_artifacts(source_id="s1", artifact_type="citation_entry")
    service.assign_citation(cite["artifact_id"], entries[0]["artifact_id"])
    service.sync_extraction_artifacts("s1", stages=["citations"])
    assert service.citation_assignments("s1")[cite["artifact_id"]] == entries[0]["artifact_id"]
