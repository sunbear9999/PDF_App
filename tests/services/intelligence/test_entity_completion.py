"""Document-level entity refinement and completion rules (generic, not per-PDF)."""
from core.models.extraction_models import DocumentBlock
from core.models.intelligence_models import EntityMention
from core.services.extraction.citation_extraction_service import InTextCitationExtractor
from core.services.intelligence import entity_mention_completion as completion
from core.services.intelligence.entity_refinement import EntityMentionRefiner, defined_acronyms


def _m(text, surface, etype, sid="s1", occurrence=0):
    start = -1
    for _ in range(occurrence + 1):
        start = text.index(surface, start + 1)
    return EntityMention(surface_text=surface, entity_type=etype, sentence_id=sid,
                         char_start=start, char_end=start + len(surface))


def _refine(text, rows):
    return EntityMentionRefiner().refine([_m(text, *row) for row in rows], {"s1": text})


def _types(mentions):
    return {(m.surface_text, m.entity_type) for m in mentions}


def test_defined_acronym_is_found_in_every_later_sentence():
    texts = {"s1": "This essay studies artificial intelligence (AI) systems.",
             "s2": "Bias in AI is common, and AI audits help."}
    template = EntityMention(surface_text="", entity_type="CONCEPT", sentence_id="s2")
    found = completion.complete([], texts, defined_acronyms(texts.values()), {"s2": template})
    assert [m.surface_text for m in found] == ["AI", "AI"]
    assert {m.normalized_key for m in found} == {found[0].normalized_key}


def test_coordinated_acronyms_share_the_recognised_type():
    text = "approval by a regulatory body (US FDA, UK MHRA or EU MDA) is required"
    found = completion.complete([_m(text, "FDA", "ORG"), _m(text, "UK", "LOCATION")], {"s1": text}, {})
    assert {("MHRA", "ORG"), ("MDA", "ORG"), ("FDA", "ORG")} <= _types(found)
    assert ("US", "ORG") not in _types(found)


def test_court_name_replaces_ner_fragments():
    text = "UNITED STATES COURT OF APPEALS FOR THE NINTH CIRCUIT"
    found = completion.complete([_m(text, "UNITED STATES COURT OF", "ORG"), _m(text, "APPEALS", "ORG")],
                                {"s1": text}, {})
    assert _types(found) == {(text, "ORG")}


def test_courts_in_running_prose_are_not_names():
    text = "The Wyoming courts held that this Court erred."
    found = completion.complete([_m(text, "Wyoming", "LOCATION")], {"s1": text}, {})
    assert _types(found) == {("Wyoming", "LOCATION")}


def test_split_person_name_is_joined():
    text = "Defendant James Many White Horses appealed."
    found = _refine(text, [("James Many", "PERSON"), ("White Horses", "ORG")])
    assert ("James Many White Horses", "PERSON") in _types(found)


def test_type_evidence_from_titles_initials_heads_and_citations():
    text = ("Justice SOTOMAYOR wrote that J. Medicine Crow described Bighorn National Forest, "
            "and the Cody Municipal Code applies (Jung 2006).")
    found = _refine(text, [("Justice SOTOMAYOR", "ORG"), ("J. Medicine Crow", "ORG"),
                           ("Bighorn National Forest", "ORG"), ("Cody Municipal Code", "PERSON"),
                           ("Jung", "LOCATION")])
    assert _types(found) == {("Justice SOTOMAYOR", "PERSON"), ("J. Medicine Crow", "PERSON"),
                             ("Bighorn National Forest", "LOCATION"), ("Cody Municipal Code", "LAW"),
                             ("Jung", "PERSON")}


def test_noise_drops_keep_the_country_us():
    text = "In the US, 7 Stat. 266 and Ann. Rep. were cited; see Mille Lacs, 526 U.S. at 207 (Minnesota v. Mille Lacs)."
    found = _refine(text, [("US", "LOCATION"), ("7 Stat", "PERSON"), ("Ann", "PERSON"), ("Mille Lacs", "PERSON")])
    assert _types(found) == {("US", "LOCATION")}


def test_treatise_citations_by_title():
    text = ("See F. Hoxie, Parading Through History 88-90 (1995). "
            "In the United States 12 (1999) data were scarce. 28 Cong. Rec. 6231 (1896).")
    block = DocumentBlock("b", "d", 0, "paragraph", text, text)
    found = {(c.citation_type, c.raw_text) for c in InTextCitationExtractor().extract([block], "d")}
    assert ("secondary", "Parading Through History 88-90 (1995)") in found
    assert ("legal", "28 Cong. Rec. 6231 (1896)") in found
    assert not any("United States 12" in raw for _t, raw in found)
