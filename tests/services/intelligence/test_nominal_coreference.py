from core.models.intelligence_models import EntityMention
from core.services.intelligence.entities.coreference import link_nominals
from core.services.intelligence.entity_extractor import normalize_key


def _rows(texts):
    return [{"storage_ref_id": f"s{i}", "exact_text": text, "section_path": ["Opinion"],
             "locator": {"page": 0, "block_id": f"d_p0_b{i}", "char_start": 0}} for i, text in enumerate(texts)]


def _m(surface, kind, sentence, text):
    start = text.index(surface)
    return EntityMention(surface, kind, sentence_id=sentence, char_start=start, char_end=start + len(surface),
                         normalized_key=normalize_key(surface, kind))


def _templates(rows):
    return {r["storage_ref_id"]: EntityMention("", "CONCEPT", sentence_id=r["storage_ref_id"], metadata={}) for r in rows}


def test_definite_description_links_to_the_unique_recent_name():
    texts = ["The Crow Tribe signed in 1868.", "Later the Tribe hunted there.", "The Tribe of Judah is unrelated."]
    rows = _rows(texts)
    found = link_nominals([_m("Crow Tribe", "ORG", "s0", texts[0])], rows, _templates(rows))
    assert [(m.sentence_id, m.surface_text, m.entity_type, m.normalized_key) for m in found] == [
        ("s1", "Tribe", "ORG", normalize_key("Crow Tribe", "ORG"))]
    assert texts[1][found[0].char_start:found[0].char_end] == "Tribe"


def test_two_candidates_or_a_standalone_name_abstain():
    texts = ["The Crow Tribe and the Ute Tribe met.", "Then the Tribe left."]
    rows = _rows(texts)
    mentions = [_m("Crow Tribe", "ORG", "s0", texts[0]), _m("Ute Tribe", "ORG", "s0", texts[0])]
    assert link_nominals(mentions, rows, _templates(rows)) == []
    texts = ["The District Court ruled.", "The Court reversed.", "Then the Court held."]
    rows = _rows(texts)
    mentions = [_m("The District Court", "ORG", "s0", texts[0]), _m("The Court", "ORG", "s1", texts[1])]
    assert link_nominals(mentions, rows, _templates(rows)) == []


def test_head_shared_by_many_names_is_never_relinked():
    texts = ["The Wyoming district court ruled.", "The Mille Lacs Court disagreed.", "The Race Horse Court held.",
             "Today the Court reverses."]
    rows = _rows(texts)
    mentions = [_m(name, "ORG", f"s{i}", texts[i]) for i, name in
                enumerate(["Wyoming district court", "Mille Lacs Court", "Race Horse Court"])]
    assert link_nominals(mentions, rows, _templates(rows)) == []
