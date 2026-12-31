"""Reading list end to end on a small in-memory project (fake vectors, no model)."""
from core.models.intelligence_models import ArtifactRecord
from core.registries.known_work_registry import KnownWorkRegistry
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.entity_index_service import EntityIndexService
from core.services.intelligence.reading_list import ReadingListService
from core.services.intelligence.reading_list.service import ReadingListCancelled
from core.services.intelligence.research_focus_service import ResearchFocusService
from tests.services.intelligence.vector_fakes import FakeLLM, Project, add_entity, letters_vector


def _row(pm, identity, kind, text, page, source="s1", block="b1", **fields):
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id=identity, source_id=source, artifact_type=kind, storage_ref_type="test", storage_ref_id=identity,
        exact_text=text, locator={"page": page, "block_id": block}, **fields))


def _mention(pm, identity, entity_id, page, source="s1", block="b1", region="body"):
    _row(pm, identity, "entity_mention", "RCV", page, source, block, parent_artifact_id=entity_id,
         metadata={"region": region, "entity_type": "LAW"})


def _project():
    pm = Project(sources=("s1", "s2"))
    add_entity(pm, "rcv", "Ranked Choice Voting", "LAW", mentions=4, aliases=["RCV"])
    for i, page in enumerate((44, 45, 120)):
        _mention(pm, f"m{i}", "rcv", page, block=f"b{page}")
    _mention(pm, "m-notes", "rcv", 46, block="b46", region="note")            # outside default regions
    _row(pm, "sent45", "sentence", "voter turnout rose sharply", 45, block="b45",
         metadata={"structure": {"region": "body", "printed_page_label": "38"}})
    _row(pm, "sent200", "sentence", "an unrelated passage about weather", 200, block="b200")
    _row(pm, "entry1", "citation_entry", "Smith 2019 Turnout and ranked ballots", None, block="refs",
         metadata={"title": "Turnout and ranked ballots", "year": 2019, "authors": ["Smith, J."]})
    _row(pm, "entry2", "citation_entry", "Doe 2001 Weather", None, block="refs", metadata={"title": "Weather", "year": 2001})
    _row(pm, "cite1", "in_text_citation", "(Smith 2019)", 45, block="b45",
         metadata={"assigned_bibliography_artifact_id": "entry1"})
    _row(pm, "entry1b", "citation_entry", "Smith, J. (2019). Turnout and Ranked Ballots.", None, source="s2",
         metadata={"title": "Turnout and Ranked Ballots", "year": 2019, "authors": ["J. Smith"]})
    llm = FakeLLM()
    for identity, text in (("sent45", "voter turnout rose sharply"), ("sent200", "an unrelated passage about weather")):
        llm.collection.upsert([identity], [letters_vector("search_document: " + text)],
                              metadatas=[{"artifact_type": "sentence", "source_id": "s1"}])
    index = EntityIndexService(pm, llm)
    index.sync()
    focus = ResearchFocusService(pm)
    service = ReadingListService(pm, ArtifactService(pm), index, llm, focus, KnownWorkRegistry())
    return pm, llm, service, focus


def _request(**extra):
    return {"terms": [{"text": "RCV"}, {"text": "voter turnout", "scope": "general", "threshold": 0.7}],
            "max_span": 3, **extra}


def test_ranges_rank_two_concepts_first_with_printed_pages_and_info():
    _pm, _llm, service, _ = _project()
    result = service.build(_request())
    first = result["ranges"][0]
    assert (first["start"], first["end"], first["coverage"]) == (45, 45, "2/2")
    assert first["place"] == "p. 38 (PDF 46)"
    assert any("alias" in line for line in first["info"]) and "Strength" in first["info"][-1]
    assert all(r["start"] != 46 for r in result["ranges"])                      # notes region excluded
    rcv, turnout = result["matches"]
    assert rcv["entities"][0]["name"] == "Ranked Choice Voting" and rcv["entities"][0]["via"] == "alias"
    assert rcv["total"] == 3 and [h["artifact_id"] for h in turnout["hits"]] == ["sent45"]
    assert result["scope"] == {"sources": 2}


def test_recommendations_cluster_the_same_work_and_explain_context():
    _pm, _llm, service, _ = _project()
    [rec] = service.build(_request())["sources"]
    assert rec["title"] == "Turnout and ranked ballots" and sorted(rec["entry_ids"]) == ["entry1", "entry1b"]
    assert rec["context_count"] == 1 and rec["in_range"] and rec["terms"] == [0, 1]
    assert any("same paragraph" in line for line in rec["info"])
    assert rec["jump_artifact_id"] == "cite1"


def test_known_works_are_badged_or_hidden():
    pm, llm, service, focus = _project()
    registry = KnownWorkRegistry()
    registry.register("lib", lambda work: "In Zotero" if "turnout" in work["title"].lower() else "")
    service.known_work_registry = registry
    assert service.build(_request())["sources"][0]["known"] == "In Zotero"
    assert service.build(_request(hide_known=True))["sources"] == []


def test_scope_min_terms_cancel_and_no_model():
    pm, llm, service, _ = _project()
    assert service.build(_request(source_ids=["s2"]))["ranges"] == []
    assert all(r["coverage"] == "2/2" for r in service.build(_request(min_unique_terms=2))["ranges"])
    try:
        service.build(_request(), cancel_check=lambda: True)
    except ReadingListCancelled:
        pass
    else:
        raise AssertionError("cancel ignored")
    llm.ai_enabled = False
    result = service.build(_request())
    assert "embedding model" in result["matches"][1]["unavailable"] and result["matches"][0]["total"] == 3
    assert result["matches"][1]["total"] == 1 and result["matches"][1]["hits"][0]["via"] == "uses the words"


def test_general_terms_find_the_words_and_skip_old_vectors():
    from core.services.intelligence.embedding_identity import embedding_input_hash
    pm, llm, service, _ = _project()
    db = pm.db_intelligence
    row = db.get_artifact("sent45")
    db.upsert_artifact_embedding("sent45", {          # embedded before task prefixes existed
        "source_id": "s1", "embedding_ref_type": "chroma", "embedding_ref_id": "sent45", "status": "complete",
        "model_role": "embedding_model", "model_name": "nomic-embed-text",
        "input_hash": embedding_input_hash("nomic-embed-text", row, with_profile=False)})
    result = service.build({"terms": [{"text": "turnouts", "scope": "general", "threshold": 0.95},
                                      {"text": "weather", "scope": "general", "threshold": 0.95}]})
    first, second = result["matches"]
    assert first["total"] == 0                       # "turnouts" is not written; its only vector is legacy
    assert second["total"] == 1 and second["hits"][0]["via"] == "uses the words"
    assert "vectors" not in result                   # unindexed sources are the app-wide toast's job now


def test_an_entity_term_that_names_nothing_says_how_to_find_it():
    _pm, _llm, service, _ = _project()
    result = service.build({"terms": [{"text": "zzqx"}]})
    assert "Tick General" in result["matches"][0]["unavailable"]


def test_saved_lists_round_trip_and_report_staleness():
    pm, _llm, service, focus = _project()
    result = service.build(_request())
    saved = service.save_list("Ballots", result["request"], result)
    assert [row["name"] for row in service.list_saved()["lists"]] == ["Ballots"]
    opened = service.open_saved(saved["id"])
    assert opened["result"]["ranges"][0]["start"] == 45 and opened["stale"] is False
    pm.db_intelligence._conn.execute(
        "INSERT INTO intelligence_knowledge_revisions(source_id, family, revision) VALUES ('s1','entities',99)")
    assert service.open_saved(saved["id"])["stale"] is True
    service.delete_saved(saved["id"])
    assert service.list_saved()["lists"] == []


def test_research_focuses_load_as_concept_rows():
    _pm, _llm, service, focus = _project()
    focus.set_entity_focus("rcv")
    focus.set_concept_focus("voter turnout", threshold=0.7)
    assert sorted(service.focus_terms(), key=lambda row: row["text"]) == [{"text": "Ranked Choice Voting", "scope": "entities", "threshold": None},
                                     {"text": "voter turnout", "scope": "general", "threshold": 0.7}]


def test_a_model_that_does_not_answer_leaves_the_words():
    """The example project ships vectors; a reader without a model still gets a list."""
    _pm, _llm, service, _ = _project()

    class NoAnswer:
        def has_vectors(self): return True
        def search(self, *_args, **_kwargs): raise RuntimeError("refused")
    service.entity_index_service = NoAnswer()
    result = service.build(_request())
    assert result["ranges"] and "spelling only" in result["matches"][0]["unavailable"]
