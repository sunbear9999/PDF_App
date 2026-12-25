from core.models.intelligence_models import ArtifactRecord, EntityMention
from core.models.producer_models import deterministic
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.entities import cross_doc_resolution
from core.services.intelligence.entities.project_lexicon import LexiconDigest, Owner, ProjectLexicon, build_lexicon
from core.services.intelligence.entities.project_linking import ProjectEntityLinker
from core.services.intelligence.entities.publish import MentionPublisher, rebuild_canonical
from core.services.intelligence.entity_extraction_pipeline import EntityExtractionPipeline
from core.services.intelligence.entity_extractor import normalize_key
from tools.extraction_eval.pipeline_run import _memory_project


def _project():
    pm = _memory_project()
    return pm, ArtifactService(pm)


def _sentence(pm, source, index, text, block_type="paragraph"):
    key = f"{source}:s{index}"
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id=ArtifactRecord.stable_id(source, "sentence", "extraction_sentences", key), source_id=source,
        artifact_type="sentence", storage_ref_type="sentence", storage_ref_id=key, exact_text=text,
        locator={"page": 0, "block_id": f"{source}_p0_b{index}", "char_start": 0, "char_end": len(text)},
        metadata={"block_type": block_type}))
    return key


def _direct(service, source, names):
    """Publish direct mentions: (surface, type, sentence key, text)."""
    mentions = []
    for surface, kind, sentence, text, *settled in names:
        start = text.index(surface)
        mentions.append(EntityMention(surface, kind, doc_id=source, sentence_id=sentence, char_start=start,
                                      char_end=start + len(surface), normalized_key=normalize_key(surface, kind),
                                      extractor_id="general_ner", confidence=0.8,
                                      metadata={"type_settled": True} if settled else {}))
    published = MentionPublisher(service, {"general_ner": deterministic("general_ner")}, {"id": source}).publish(
        mentions, {}, lambda: False)
    for canonical, (kind, key) in published.rebuild.items():
        rebuild_canonical(service.db, canonical, kind, key)


def _linker(service):
    return ProjectEntityLinker(service, EntityExtractionPipeline._templates)


def _linked(pm, source):
    rows = pm.db_intelligence.list_artifacts(source_id=source, artifact_type="entity_mention", limit=1000)
    return [r for r in rows if (r.get("metadata") or {}).get("method") == "project_propagated"]


def _two_documents(pm, service, b_text="They travelled from Tekanto to the coast and back."):
    texts = ["Officers in Tekanto voted.", "From Tekanto came the letter."]
    keys = [_sentence(pm, "a.pdf", i, t) for i, t in enumerate(texts)]
    _direct(service, "a.pdf", [("Tekanto", "LOCATION", k, t) for k, t in zip(keys, texts)])
    _sentence(pm, "b.pdf", 0, b_text)


def test_a_name_established_elsewhere_is_found_with_a_reason_and_shares_the_entity():
    pm, service = _project()
    _two_documents(pm, service)
    written = _linker(service).link({"id": "b.pdf"})
    rows = _linked(pm, "b.pdf")
    assert [r["exact_text"] for r in rows] == ["Tekanto"] and written
    meta = rows[0]["metadata"]
    assert meta["stage"] == "entity_linking" and meta["reason"]["rule"] == "project_lexicon"
    canonical = pm.db_intelligence.get_artifact(rows[0]["parent_artifact_id"])
    assert canonical["metadata"]["source_count"] == 2


def test_linking_converges_and_retires_its_own_mentions_only():
    pm, service = _project()
    _two_documents(pm, service)
    digest = build_lexicon(pm.db_intelligence.entity_lexicon_rows()).digest()
    _linker(service).link({"id": "b.pdf"})
    assert build_lexicon(pm.db_intelligence.entity_lexicon_rows()).digest() == digest   # output never feeds the table
    first = {r["artifact_id"] for r in _linked(pm, "b.pdf")}
    _linker(service).link({"id": "b.pdf"})
    assert {r["artifact_id"] for r in _linked(pm, "b.pdf")} == first
    assert len(pm.db_intelligence.list_artifacts(source_id="a.pdf", artifact_type="entity_mention", limit=10)) == 2


def test_weak_ambiguous_and_common_word_names_are_not_applied():
    pm, service = _project()
    text = "Reading in Oslo was slow."
    key = _sentence(pm, "a.pdf", 0, text)
    _direct(service, "a.pdf", [("Oslo", "LOCATION", key, text)])            # one mention, unsettled: too weak
    _sentence(pm, "b.pdf", 0, "He moved to Oslo after the war.")
    _linker(service).link({"id": "b.pdf"})
    assert _linked(pm, "b.pdf") == []
    # A one-word name: lowercase use here, or only sentence-initial capitals, proves nothing.
    pm, service = _project()
    a = ["The Court ruled.", "A Court sat."]
    keys = [_sentence(pm, "a.pdf", i, t) for i, t in enumerate(a)]
    _direct(service, "a.pdf", [("Court", "ORG", k, t) for k, t in zip(keys, a)])
    _sentence(pm, "b.pdf", 0, "The Court sat near the court house.")
    _sentence(pm, "c.pdf", 0, "Court sessions were short that year.")
    _linker(service).link({"id": "b.pdf"})
    _linker(service).link({"id": "c.pdf"})
    assert _linked(pm, "b.pdf") == [] and _linked(pm, "c.pdf") == []


def test_names_typed_differently_in_the_project_or_bare_surnames_are_not_applied():
    pm, service = _project()
    a, c = ["In Merida it rained.", "Near Merida it rained."], ["Merida wrote it.", "Merida said so."]
    keys = [_sentence(pm, "a.pdf", i, t) for i, t in enumerate(a)]
    other = [_sentence(pm, "c.pdf", i, t) for i, t in enumerate(c)]
    _direct(service, "a.pdf", [("Merida", "LOCATION", k, t) for k, t in zip(keys, a)])
    _direct(service, "c.pdf", [("Merida", "PERSON", k, t) for k, t in zip(other, c)])
    _sentence(pm, "b.pdf", 0, "They left for Merida at dawn.")
    linker = _linker(service)
    linker.link({"id": "b.pdf"})
    assert _linked(pm, "b.pdf") == []
    linker.link({"id": "a.pdf"})
    edges = pm._conn.execute("SELECT metadata_json FROM intelligence_artifact_edges WHERE edge_type=?",
                             (cross_doc_resolution.EDGE_TYPE,)).fetchall()
    assert len(edges) == 1 and "same_spelling" in edges[0][0]


def test_rejected_mentions_stay_rejected_across_reruns():
    pm, service = _project()
    _two_documents(pm, service)
    _linker(service).link({"id": "b.pdf"})
    row = _linked(pm, "b.pdf")[0]
    pm._conn.execute("UPDATE intelligence_artifacts SET review_state='rejected' WHERE artifact_id=?", (row["artifact_id"],))
    _linker(service).link({"id": "b.pdf"})
    assert pm.db_intelligence.get_artifact(row["artifact_id"])["review_state"] == "rejected"


def _owner(surface, kind, sources, canonical=None):
    key = normalize_key(surface, kind)
    return Owner(kind, key, canonical or f"c:{kind}:{key}", surface, direct=3, sources=set(sources))


def _proposals(owners, source="a"):
    lexicon = ProjectLexicon()
    for owner in owners:
        lexicon.by_surface.setdefault(owner.surface.casefold(), []).append(owner)
    return {(p.rule, p.first.surface, p.second.surface) for p in cross_doc_resolution.propose(lexicon, source)}


def test_proposals_need_a_unique_partner_and_never_pair_different_numbers_or_a_name_with_its_courts():
    assert _proposals([_owner("Lockhart", "PERSON", "a"), _owner("James Lockhart", "PERSON", "b")]) == {
        ("surname", "Lockhart", "James Lockhart")}
    assert _proposals([_owner("Lockhart", "PERSON", "a"), _owner("James Lockhart", "PERSON", "b"),
                       _owner("Ann Lockhart", "PERSON", "b")]) == set()
    assert _proposals([_owner("ICWA", "LAW", "a"), _owner("Indian Child Welfare Act", "LAW", "b")]) == {
        ("acronym", "ICWA", "Indian Child Welfare Act")}
    assert _proposals([_owner("Campeche", "LOCATION", "a"), _owner("Campechc", "LOCATION", "b")]) == {
        ("spelling", "Campeche", "Campechc")}
    assert _proposals([_owner("Title 25 Code", "LAW", "a"), _owner("Title 26 Code", "LAW", "b")]) == set()
    assert _proposals([_owner("United States", "LOCATION", "a"), _owner("United States Court", "LOCATION", "b")]) == set()
    assert _proposals([_owner("Lockhart", "PERSON", "b"), _owner("James Lockhart", "PERSON", "c")]) == set()    # not here


def test_lexicon_digest_is_cached_until_an_entities_run_finishes():
    pm, service = _project()
    _two_documents(pm, service)
    db, calls = pm.db_intelligence, []
    rows = db.entity_lexicon_rows
    db.entity_lexicon_rows = lambda: calls.append(1) or rows()
    digest = LexiconDigest()
    assert digest(db) == digest(db) and len(calls) == 1


def test_ordinary_words_one_document_tagged_and_all_caps_lines_are_not_linked():
    pm, service = _project()
    a = ["Officers saw The Court sit in Washington.", "Later The Court met in Washington again."]
    keys = [_sentence(pm, "a.pdf", i, t) for i, t in enumerate(a)]
    _direct(service, "a.pdf", [(name, kind, k, t) for k, t in zip(keys, a)
                              for name, kind in (("The Court", "ORG"), ("Washington", "LOCATION"))])
    _sentence(pm, "c.pdf", 0, "the court below agreed with the parties.")       # lowercase anywhere in the project
    _sentence(pm, "b.pdf", 0, "Lawyers told The Court that Washington had no claim.")
    _sentence(pm, "b.pdf", 1, "STATE OF WASHINGTON v. SMITH")
    _linker(service).link({"id": "b.pdf"})
    assert [(r["exact_text"], r["locator"]["sentence_id"]) for r in _linked(pm, "b.pdf")] == [("Washington", "b.pdf:s0")]


def test_fragments_and_short_generic_words_are_never_proposed():
    assert _proposals([_owner("U ted States", "LOCATION", "a"), _owner("U ted States", "ORG", "b")]) == set()
    assert _proposals([_owner("Act", "LAW", "a"), _owner("Act", "ORG", "b")]) == set()
    assert _proposals([_owner("Tekanto", "LOCATION", "a"), _owner("Tekanto", "PERSON", "b")]) == {
        ("same_spelling", "Tekanto", "Tekanto")}


def test_abbreviations_and_names_cut_off_at_a_function_word_are_not_linked():
    pm, service = _project()
    a = ["The Okla court sat. Okla agreed.", "Judges of Okla ruled.", "COURT OF APPEALS OF the state."]
    keys = [_sentence(pm, "a.pdf", i, t) for i, t in enumerate(a)]
    _direct(service, "a.pdf", [("Okla", "LOCATION", keys[0], a[0]), ("Okla", "LOCATION", keys[1], a[1]),
                              ("APPEALS OF", "ORG", keys[2], a[2]), ("APPEALS OF", "ORG", keys[2], a[2] + " ")])
    _sentence(pm, "b.pdf", 0, "Lawyers in Okla. disagreed with the APPEALS OF clerks.")
    _linker(service).link({"id": "b.pdf"})
    assert _linked(pm, "b.pdf") == []


def test_lowercase_vocabulary_is_read_once_and_refreshed_when_sentences_change():
    pm, _ = _project()
    _sentence(pm, "a", 0, "The court met in Court House; courtesy matters.")
    db = pm.db_intelligence
    assert db.words_used_lowercase({"court", "house", "courtesy", "maya"}) == {"court", "courtesy"}
    _sentence(pm, "a", 1, "the house of the maya")
    assert db.words_used_lowercase({"house", "maya"}) == {"house", "maya"}
    _sentence(pm, "a", 1, "the Maya")                       # the same sentence, edited in place
    assert db.words_used_lowercase({"house", "maya"}) == set()


def test_project_wide_stages_queue_after_per_source_work():
    from unittest.mock import MagicMock
    from core.registries.intelligence_stage_registry import IntelligenceStageRegistry, builtin_stage_specs
    from core.services.intelligence.intelligence_scheduler import PROJECT_STAGE_PRIORITY, IntelligenceScheduler
    queued = {}

    class Registry:
        def enqueue_runner(self, runner, job_name, job_type="Agent", is_express=False, metadata=None):
            job = MagicMock(id=f"job-{metadata['stage']}", source_id=metadata["source_id"], stage=metadata["stage"])
            queued[metadata["stage"]] = metadata.get("priority")
            return job

    pm, service = _project()
    stages = IntelligenceStageRegistry()
    for spec in builtin_stage_specs():
        stages.register(spec)
    scheduler = IntelligenceScheduler(process_registry=Registry(), project_manager=pm, artifact_service=service,
                                      stage_registry=stages)
    scheduler._is_stage_current = lambda *_: False
    scheduler.enqueue_stage("a", "entities", force=True)
    scheduler.enqueue_stage("a", "entity_linking", force=True)
    assert queued["entity_linking"] >= PROJECT_STAGE_PRIORITY > queued["entities"]
