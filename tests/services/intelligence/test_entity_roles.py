"""Titles and roles are TITLE entities, separate from the people who hold them."""
from core.models.entity_categories import TYPE_LABELS
from core.models.intelligence_models import EntityMention
from core.registries.pattern_detector_registry import PatternDetectorRegistry
from core.services.intelligence.entities import roles


def run(surface, kind="PERSON"):
    registry = PatternDetectorRegistry()
    registry.seed_builtin_packs()
    out = roles.apply([EntityMention(surface, kind, sentence_id="s", char_start=10, char_end=10 + len(surface))], registry)
    return [(m.surface_text, m.entity_type, m.char_start, m.metadata.get("title")) for m in out]


def test_a_bare_title_is_a_title():
    assert run("Justice") == [("Justice", "TITLE", 10, None)]
    assert run("Secretary of the Interior", "ORG")[0][1] == "TITLE"
    assert run("the Governor")[0][1] == "TITLE"
    assert TYPE_LABELS["TITLE"] == "Title / role"


def test_a_titled_person_splits_with_exact_offsets():
    assert run("Chief Justice Roberts") == [("Chief Justice", "TITLE", 10, None), ("Roberts", "PERSON", 24, "Chief Justice")]
    assert run("JUSTICE THOMAS") == [("JUSTICE", "TITLE", 10, None), ("THOMAS", "PERSON", 18, "JUSTICE")]


def test_organisations_citations_and_lowercase_words_are_left_alone():
    assert run("General Motors", "ORG") == [("General Motors", "ORG", 10, None)]
    assert run("Supreme Court", "ORG") == [("Supreme Court", "ORG", 10, None)]
    assert run("Duke L. J. 999") == [("Duke L. J. 999", "PERSON", 10, None)]
    assert run("justice") == [("justice", "PERSON", 10, None)]
    assert run("Gorsuch") == [("Gorsuch", "PERSON", 10, None)]
