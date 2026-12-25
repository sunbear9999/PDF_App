from core.models.intelligence_models import EntityMention
from core.services.intelligence.entities.surfaces import complete, eligible
from core.services.intelligence.entities.context_types import apply
from core.services.intelligence.entity_extractor import normalize_key


def test_known_name_propagates_exact_offsets_in_heading_and_body_but_not_reference():
    accepted = EntityMention("Renée Vidal", "PERSON", sentence_id="s1", char_start=0, char_end=11,
                             normalized_key="renee vidal")
    texts = ["Renée Vidal wrote this.", "A later report names Renee Vidal and Renée Vidal.", "Renée Vidal", "Renée Vidal"]
    records = [{"storage_ref_id": f"s{i+1}", "exact_text": text,
                "metadata": {"block_type": ["paragraph", "paragraph", "heading", "bibliography"][i]}}
               for i, text in enumerate(texts)]
    templates = {f"s{i+1}": EntityMention("", "PERSON", sentence_id=f"s{i+1}") for i in range(4)}
    result = complete([accepted], records, templates)
    assert len(result) == 4
    for mention in result:
        text = texts[int(mention.sentence_id[1:])-1]
        assert text[mention.char_start:mention.char_end] == mention.surface_text
    assert all(m.normalized_key == "renee vidal" for m in result)
    assert not eligible(records[2])


def test_ambiguous_surface_is_not_propagated():
    mentions = [EntityMention("Jordan", kind, sentence_id=f"s{i}", normalized_key="jordan")
                for i, kind in enumerate(["PERSON", "LOCATION"])]
    rows = [{"storage_ref_id": "s2", "exact_text": "Jordan appears here."}]
    assert len(complete(mentions, rows, {"s2": EntityMention("", "PERSON", sentence_id="s2")})) == 2


def test_context_can_outvote_incorrect_place_label():
    text = "The village of Évora was recorded."
    start = text.index("Évora")
    mention = EntityMention("Évora", "PERSON", sentence_id="s", char_start=start, char_end=start+5)
    apply([mention], {"s": text})
    assert mention.entity_type == "LOCATION"
    assert mention.metadata["type_reasons"] == ["LOCATION_before"]


def test_normalization_folds_accents_and_group_plurals_only():
    assert normalize_key("The Alvans", "NORP") == normalize_key("Alvan", "NORP")
    assert normalize_key("Évora", "LOCATION") == normalize_key("Evora", "LOCATION")
    assert normalize_key("Wells", "PERSON") != normalize_key("Well", "PERSON")


def test_context_outvotes_repeated_ner_error_without_conflating_language_and_people():
    texts = {str(i): 'Évora was mentioned again.' for i in range(20)}
    texts['cue'] = 'The village of Évora was founded here.'
    mentions = [EntityMention('Évora', 'PERSON', sentence_id=s, char_start=t.index('Évora'), char_end=t.index('Évora')+5)
                for s, t in texts.items()]
    apply(mentions, texts)
    assert {m.entity_type for m in mentions} == {'LOCATION'}
    texts = {'a': 'The Alvan language was documented.', 'b': 'The Alvan people settled here.'}
    mentions = [EntityMention('Alvan', 'PERSON', sentence_id=s, char_start=4, char_end=9) for s in texts]
    apply(mentions, texts)
    assert [m.entity_type for m in mentions] == ['LANGUAGE', 'NORP']


def test_repeated_name_in_cross_block_sentence_maps_to_its_own_occurrence():
    from core.models.extraction_models import DocumentBlock
    from core.services.intelligence.mention_coordinates import mention_spans
    left = 'Renée Vidal described the records and'
    right = 'then Renée Vidal returned to the archive.'
    blocks = {str(i): DocumentBlock(str(i), 's', i, 'paragraph', t, t) for i, t in enumerate([left, right])}
    text = left+' '+right
    sentence = {'exact_text': text, 'locator': {'source_spans': [
        {'block_id': k, 'page': b.page_num, 'char_start': 0, 'char_end': len(b.exact_text)} for k, b in blocks.items()]}}
    start = text.rindex('Renée Vidal')
    result = mention_spans(sentence, {'char_start': start, 'char_end': start+11}, blocks.get)
    assert result == [{'block_id': '1', 'page': 1, 'char_start': 5, 'char_end': 16}]


def test_unique_surname_resolution_respects_titles_ambiguity_and_never_merge():
    from core.services.intelligence.entities.names import resolve
    def names(*values):
        return [EntityMention(v, 'PERSON', normalized_key=normalize_key(v)) for v in values]
    rows = names('Fray Diego de Solís', 'Solís', 'Diego')
    resolve(rows)
    assert rows[0].normalized_key == rows[1].normalized_key == 'diego de solis'
    assert rows[2].normalized_key == 'diego'
    rows = names('Diego Solís', 'Ana Solís', 'Solís')
    resolve(rows)
    assert rows[-1].normalized_key == 'solis' and len(rows[-1].metadata['name_candidates']) == 2
    rows = names('Diego Solís', 'Solís')
    resolve(rows, constraints=[{'source_key': 'solis', 'other_key': 'diego solis'}])
    assert rows[-1].normalized_key == 'solis'


def test_appositive_acronym_definition_keeps_concept_type():
    from core.services.intelligence.entity_refinement import defined_acronyms
    assert defined_acronyms(['The model uses Machine Learning models, or ML, to learn.'])['ML'] == ('CONCEPT', 'Machine Learning')


def test_rerun_retires_mentions_and_refreshes_cross_document_canonical_counts():
    import sqlite3
    from types import SimpleNamespace
    from core.db.intelligence_db import IntelligenceDB
    from core.models.intelligence_models import ArtifactRecord
    from core.services.intelligence.artifact_service import ArtifactService
    from core.services.intelligence.entity_extraction_pipeline import EntityExtractionPipeline
    connection = sqlite3.connect(":memory:")
    pm = SimpleNamespace(_conn=connection)
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    service = ArtifactService(pm)
    class Extractor:
        id = "fixture"
        def extract(self, text, context):
            return [EntityMention("Renée Vidal", "PERSON", char_start=0, char_end=11,
                                  normalized_key="renee vidal", extractor_id=self.id)] if text.startswith("Renée") else []
    pipeline = EntityExtractionPipeline(pm, service, SimpleNamespace(all=lambda: [Extractor()]))
    try:
        for source in ("a", "b"):
            service.db.upsert_artifact(ArtifactRecord(artifact_id="sentence:"+source, source_id=source,
                artifact_type="sentence", exact_text="Renée Vidal described the collection.", storage_ref_id=source))
            pipeline.run({"id": source})
        canonical = service.db.list_artifacts(artifact_type="entity")[0]
        assert canonical["metadata"]["mention_count"] == 2
        for source, expected in (("a", 1), ("b", 0)):
            service.db.upsert_artifact(ArtifactRecord(artifact_id="sentence:"+source, source_id=source,
                artifact_type="sentence", exact_text="The collection was described.", storage_ref_id=source))
            pipeline.run({"id": source})
            updated = service.db.get_artifact(canonical["artifact_id"])
            assert updated["metadata"]["mention_count"] == expected
            assert updated["status"] == ("complete" if expected else "superseded")
    finally:
        connection.close()


def test_alias_failure_retains_only_affected_previous_group():
    from core.services.intelligence.entities.retirement import retain_failed_group
    previous = {str(i): {"normalized_key": key, "metadata": {"entity_type": kind}}
                for i, (kind, key) in enumerate([("PERSON", "vidal"), ("LOCATION", "vidal"), ("PERSON", "okoye")])}
    assert retain_failed_group(previous, "PERSON", "vidal") == ["0"]
