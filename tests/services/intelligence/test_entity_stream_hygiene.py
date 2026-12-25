from types import SimpleNamespace

from core.models.intelligence_models import EntityMention
from core.registries.pattern_detector_registry import PatternDetectorRegistry
from core.services.intelligence.entities.publish import rebuild_canonical
from core.services.intelligence.entities.stream_filter import keep_names, merge_ocr_confusions
from core.services.intelligence.entities.surfaces import complete
from core.services.intelligence.entity_extractor import normalize_key
from core.services.intelligence.entity_refinement import EntityMentionRefiner


def _m(surface, kind, sentence="s1", start=0):
    return EntityMention(surface, kind, sentence_id=sentence, char_start=start, char_end=start + len(surface),
                         normalized_key=normalize_key(surface, kind))


def test_values_and_document_labels_leave_the_entity_stream():
    registry = PatternDetectorRegistry()
    registry.seed_builtin_packs()
    mentions = [_m("today", "DATE"), _m("3 percent", "QUANTITY"), _m("$5", "MONEY"), _m("Table 7.4", "PRODUCT"),
                _m("Appendix E", "PERSON"), _m("Ibid", "ORG"), _m("Tablet Press", "ORG"), _m("Ixil", "LOCATION")]
    assert [m.surface_text for m in keep_names(mentions, registry)] == ["Tablet Press", "Ixil"]


def test_ocr_digit_for_letter_joins_an_existing_name_only_in_ocr_text():
    clean, misread, elsewhere = _m("Tihó", "LOCATION", "s1"), _m("Tih6", "PERSON", "s2"), _m("Tih6", "PERSON", "s3")
    merge_ocr_confusions([clean, misread, elsewhere], ocr_sentences={"s2"})
    assert (misread.entity_type, misread.normalized_key) == ("LOCATION", clean.normalized_key)
    assert misread.metadata["ocr_variant_of"] == "Tihó"
    assert elsewhere.entity_type == "PERSON"  # not OCR text: left alone


def test_ocr_variant_without_a_clean_name_is_unchanged():
    orphan = _m("L6pez", "PERSON", "s2")
    merge_ocr_confusions([orphan], ocr_sentences={"s2"})
    assert orphan.normalized_key == normalize_key("L6pez", "PERSON")


def _propagate(accepted, text):
    rows = [{"storage_ref_id": "s2", "exact_text": text, "metadata": {"block_type": "paragraph"}}]
    return complete([accepted], rows, {"s2": EntityMention("", "PERSON", sentence_id="s2")})[1:]


def test_possessive_occurrence_is_a_mention_of_the_name():
    added = _propagate(_m("Trump", "PERSON"), "Trump’s use of media and Trump's rallies.")
    assert [(m.surface_text, m.char_start) for m in added] == [("Trump", 0), ("Trump", 25)]


def test_name_with_apostrophe_part_still_joins():
    added = _propagate(_m("O'Brien", "PERSON"), "Later O'Brien wrote.")
    assert [m.surface_text for m in added] == ["O'Brien"]


def test_no_proper_type_propagates_to_a_lowercase_word():
    assert _propagate(_m("Cah", "PRODUCT"), "Each cah kept records.") == []


def test_statute_appendix_reporter_is_not_an_entity():
    refined = EntityMentionRefiner().refine([_m("U. S. C. App", "PERSON")], {"s1": "See 28 U. S. C. App § 2."})
    assert refined == []


def test_alias_order_is_deterministic_for_case_variants():
    rows = [{"exact_text": text, "source_id": "d", "confidence": 0.8}
            for text in ["the District Court", "The District Court", "The district court"]]
    saved = []
    db = SimpleNamespace(list_entity_mentions_for_canonical=lambda _id: rows, get_artifact=lambda _id: None,
                         upsert_artifact=saved.append)
    rebuild_canonical(db, "c", "ORG", "district court")
    assert saved[0].metadata["aliases"] == ["The District Court", "The district court"]


def test_name_found_with_lowercase_article_still_propagates():
    added = _propagate(_m("the 1868 Treaty", "LAW"), "Under the 1868 Treaty the Crow kept rights.")
    assert [m.surface_text for m in added] == ["the 1868 Treaty"]


def test_capitalised_word_inside_a_name_must_stay_capitalised():
    assert _propagate(_m("o Ka", "PERSON"), "Ua hele o ka ua.") == []
    assert [m.surface_text for m in _propagate(_m("Trump", "PERSON"), "TRUMP spoke.")] == ["TRUMP"]


def test_caption_titles_opening_with_a_label_are_not_entities():
    mentions = [_m("TABLE 4.1 Evolution of Maya Naming Patterns", "WORK"), _m("Table Mountain", "LOCATION")]
    assert [m.surface_text for m in keep_names(mentions)] == ["Table Mountain"]


def test_short_form_glued_to_a_name_is_stripped_with_offsets():
    mention = _m("Ibid. The District Court", "ORG", start=10)
    [kept] = keep_names([mention])
    assert (kept.surface_text, kept.char_start, kept.char_end) == ("The District Court", 16, 34)


def test_record_appendix_abbreviation_is_not_an_entity():
    assert EntityMentionRefiner().refine([_m("App", "PERSON")], {"s1": "App to Pet. for Cert. 12a."}) == []


def test_author_date_reference_keeps_the_cited_author_only_in_citation_context():
    text = "See (Farriss 1984) and Windows 2000 shipped."
    cited, product = _m("Farriss 1984", "LAW", start=5), _m("Windows 2000", "PRODUCT", start=23)
    kept = keep_names([cited, product], texts={"s1": text})
    assert [(m.surface_text, m.entity_type) for m in kept] == [("Farriss", "PERSON"), ("Windows 2000", "PRODUCT")]
    assert cited.char_end == 12 and cited.metadata["role"] == "cited_author"
    [paged] = keep_names([_m("Lockhart 1992: 176", "ORG")])
    assert paged.surface_text == "Lockhart"


def test_names_stop_at_colons_and_trailing_lowercase_and_headlines_are_dropped():
    mentions = [_m("The Court: The maximum", "WORK"), _m("Court al-lowed", "ORG"),
                _m("UNITED STATES ON WRIT OF CERTIORARI", "ORG"), _m("Juan de la Cruz", "PERSON"),
                _m("BANK OF AMERICA", "ORG")]
    assert [m.surface_text for m in keep_names(mentions)] == ["The Court", "Court", "Juan de la Cruz", "BANK OF AMERICA"]
