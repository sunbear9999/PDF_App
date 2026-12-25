from collections import Counter

from core.models.intelligence_models import EntityMention
from core.services.intelligence.entities.type_resolution import (
    Usage, absorb_stragglers, decide, resolve_types,
)
from core.services.intelligence.entity_extractor import normalize_key

GROUP_TEXT = ["The Maya women kept wills.", "Maya notaries wrote in Maya.", "the Maya resisted.",
              "Among the Mayas, cah identity mattered.", "Maya cabildos met."]
PLACE_TEXT = ["He lived in Tekanto for years.", "From Tekanto came the letter.", "Tekanto sent a petition.",
              "Officers in Tekanto voted."]
PERSON_TEXT = ["Commissioner Taylor acknowledged the claim.", "Taylor emphasized the treaty.",
               "Taylor responded that game would vanish.", "Taylor, who led the talks, agreed."]


def _mentions(texts, surface, kind):
    out = []
    for i, text in enumerate(texts):
        start = text.find(surface)
        if start >= 0:
            out.append(EntityMention(surface, kind, sentence_id=f"s{i}", char_start=start, char_end=start + len(surface),
                                     normalized_key=normalize_key(surface, kind)))
    return out


def _resolve(texts, surface, kind):
    mentions = _mentions(texts, surface, kind)
    resolve_types(mentions, {f"s{i}": t for i, t in enumerate(texts)})
    return {m.entity_type for m in mentions}


def test_group_place_and_person_usage_decide_the_type():
    assert _resolve(GROUP_TEXT, "Maya", "PERSON") == {"NORP"}
    assert _resolve(PLACE_TEXT, "Tekanto", "PERSON") == {"LOCATION"}
    assert _resolve(PERSON_TEXT, "Taylor", "PERSON") == {"PERSON"}  # predicates are not attributive


def test_decision_does_not_change_with_document_length():
    short = _resolve(GROUP_TEXT, "Maya", "PERSON")
    assert _resolve(GROUP_TEXT * 10, "Maya", "PERSON") == short


def test_places_and_organisations_are_not_turned_into_groups():
    usage = Usage(10, {"attributive": 0.5, "the_bare": 0.4}, plural=False)
    assert decide(Counter(LOCATION=10), usage)[0] == "LOCATION"   # "the United States", "United States law"
    assert decide(Counter(ORG=10), usage)[0] == "ORG"             # "the Court"
    assert decide(Counter(ORG=10), Usage(10, usage.rates, plural=True))[0] == "NORP"  # "the Nahuas"


def test_full_personal_names_and_rare_names_keep_their_labels():
    usage = Usage(10, {"attributive": 0.9, "the_bare": 0.5}, plural=True)
    assert decide(Counter(PERSON=10), usage, multi_word=True)[0] == "PERSON"
    assert decide(Counter(PERSON=2), Usage(2, usage.rates)) is None


def test_repeated_locative_usage_can_correct_a_multiword_person_label():
    usage = Usage(10, {"locative": 0.3})
    assert decide(Counter(PERSON=10), usage, multi_word=True) == (
        "LOCATION", True, ["locative_usage"])


def test_resolved_mentions_keep_a_structured_audit_record():
    texts = ["He lived in Cerqueira César.", "From Cerqueira César came a letter.",
             "Officers in Cerqueira César voted."]
    mentions = _mentions(texts, "Cerqueira César", "PERSON")
    resolve_types(mentions, {f"s{i}": text for i, text in enumerate(texts)})
    assert {mention.entity_type for mention in mentions} == {"LOCATION"}
    record = mentions[0].metadata["type_decision"]
    assert record["chosen_type"] == "LOCATION"
    assert record["settled"] is True
    assert record["reasons"] == ["locative_usage"]
    assert record["usage_rates"]["locative"] == 1.0


def test_cited_authors_are_people_unless_corporate():
    usage = Usage(10, {"locative": 0.3, "cited_author": 0.5})
    assert decide(Counter(LOCATION=6, PERSON=4), usage)[0] == "PERSON"
    assert decide(Counter(ORG=10), usage)[0] == "ORG"


def test_stragglers_join_a_dominant_type_unless_explicit_evidence():
    mentions = [EntityMention("Lockhart", "PERSON", normalized_key="lockhart") for _ in range(19)]
    stray = EntityMention("Lockhart", "LOCATION", normalized_key="lockhart")
    defined = EntityMention("Lockhart", "ORG", normalized_key="lockhart", metadata={"type_evidence": True})
    absorb_stragglers(mentions + [stray, defined])
    assert stray.entity_type == "PERSON" and defined.entity_type == "ORG"


def test_a_language_reading_chooses_between_group_and_language_usage():
    usage = Usage(10, {"attributive": 0.5, "the_bare": 0.2}, plural=False)
    assert decide(Counter(NORP=10), usage)[0] == "NORP"                                   # "Nahuatl texts"
    assert decide(Counter(NORP=10), usage, support={"LANGUAGE": 1.4, "NORP": 0.2})[0] == "LANGUAGE"
    assert decide(Counter(NORP=10), usage, support={"LANGUAGE": 0.5})[0] == "NORP"         # too weak


def test_a_second_model_moves_names_to_technical_types_but_only_breaks_ties_between_core_types():
    usage = Usage(10, {})
    assert decide(Counter(LOCATION=10), usage, support={"ORG": 1.8})[0] == "LOCATION"     # "Blackfeet Reservation"
    assert decide(Counter(LOCATION=5, ORG=5), usage, support={"ORG": 1.0})[0] == "ORG"     # split labels: tie-break
    assert decide(Counter(LOCATION=10), usage, support={"CONCEPT": 1.5})[0] == "CONCEPT"   # "PD" (disease)
    assert decide(Counter(NORP=1), Usage(1, {}), support={"ORG": 1.4}) is None             # rare: needs 1.6
