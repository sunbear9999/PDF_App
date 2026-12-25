"""Entity-extraction quality: PDF artifacts must not become canonical entities,
and the entity types the Discovery dropdown offers must be reachable without a
hand-seeded project glossary.
"""
from core.services.intelligence.entity_extractor import (
    DomainPatternExtractor,
    ExtractContext,
    GeneralNERExtractor,
    clean_surface,
    is_noise_surface,
)


def _types(mentions):
    return {m.entity_type for m in mentions}


def _surfaces(mentions, entity_type):
    return {m.surface_text for m in mentions if m.entity_type == entity_type}


# ── surface sanitation ─────────────────────────────────────────────────────

def test_superscript_reference_marker_is_stripped_from_an_entity():
    assert clean_surface("¹ Institute for Environmental Studies") == (
        "Institute for Environmental Studies"
    )
    assert clean_surface("² Digiconomist") == "Digiconomist"


def test_line_wrap_inside_a_name_is_collapsed():
    assert clean_surface("Chris\nCunningham") == "Chris Cunningham"


def test_leading_digits_are_kept_because_the_number_is_the_entity():
    assert clean_surface("23 gigawatts") == "23 gigawatts"
    assert clean_surface("312.5–764.6 billion L") == "312.5–764.6 billion L"


def test_document_furniture_is_rejected():
    for surface in ("Table 3", "Figure 2b", "Equation 4", "Section 5", "Appendix II"):
        assert is_noise_surface(surface), surface


def test_hyphenated_line_fragment_is_rejected():
    assert is_noise_surface("respec-")
    assert is_noise_surface("Micro-")


def test_surface_without_letters_is_rejected():
    assert is_noise_surface("-15751")
    assert is_noise_surface("2024")


def test_real_names_survive_sanitation():
    for surface in ("Alex de Vries-Gao", "U.S. Code", "the Eleventh Amendment"):
        assert not is_noise_surface(clean_surface(surface)), surface


def test_ner_layer_drops_artifact_surfaces():
    class _Lang:
        def get_entities(self, text):
            return [
                ("¹ Institute for Environmental Studies", "ORG", 0, 37),
                ("Table 3", "LAW", 40, 47),
                ("respec-", "NORP", 50, 57),
                ("Alex de Vries-Gao", "PERSON", 60, 77),
            ]

    mentions = GeneralNERExtractor(_Lang()).extract("x", ExtractContext())
    assert [(m.entity_type, m.surface_text) for m in mentions] == [
        ("ORG", "Institute for Environmental Studies"),
        ("PERSON", "Alex de Vries-Gao"),
    ]


# ── domain types that used to be permanently empty ─────────────────────────

def test_method_and_dataset_are_found_without_a_glossary():
    text = (
        "We fine-tune the Llama-3 model on the New Zealand corpus and compare "
        "against the Adam optimizer using the ImageNet dataset."
    )
    mentions = DomainPatternExtractor().extract(text, ExtractContext())
    assert "Llama-3 model" in _surfaces(mentions, "METHOD")
    assert "Adam optimizer" in _surfaces(mentions, "METHOD")
    assert "New Zealand corpus" in _surfaces(mentions, "DATASET")
    assert "ImageNet dataset" in _surfaces(mentions, "DATASET")


def test_bare_head_noun_is_not_an_entity():
    mentions = DomainPatternExtractor().extract(
        "The dataset was small. This model failed.", ExtractContext()
    )
    assert not _types(mentions) & {"METHOD", "DATASET"}


def test_defined_acronym_becomes_one_concept_with_both_surface_forms():
    mentions = DomainPatternExtractor().extract(
        "Under the Indian Gaming Regulatory Act (IGRA), tribes may game.",
        ExtractContext(),
    )
    concepts = [m for m in mentions if m.entity_type == "CONCEPT"]
    assert {m.surface_text for m in concepts} == {
        "Indian Gaming Regulatory Act", "IGRA",
    }
    # One canonical entity: the acronym shares the expansion's resolution key.
    assert len({m.normalized_key for m in concepts}) == 1


def test_parenthetical_that_is_not_an_acronym_is_ignored():
    mentions = DomainPatternExtractor().extract(
        "the result was surprising (NOTE) and also unclear (iii).", ExtractContext()
    )
    assert "CONCEPT" not in _types(mentions)


def test_metric_still_requires_a_value_and_unit():
    mentions = DomainPatternExtractor().extract(
        "accuracy reached 73.43% overall", ExtractContext()
    )
    assert _surfaces(mentions, "METRIC") == {"73.43%"}


def test_furniture_filter_does_not_eat_real_names():
    """The roman-numeral suffix must not turn "Volvo" into "vol" + "vo"."""
    for surface in ("Figaro", "Volvo", "Secretary", "Partnership",
                    "Table Mountain Band", "Panel Data Methods", "Noteworthy"):
        assert not is_noise_surface(surface), surface


def test_bare_furniture_word_is_rejected():
    for surface in ("Fig", "Fig.", "Table", "Vol", "Section", "Note", "Part"):
        assert is_noise_surface(surface), surface


def test_capitalised_head_noun_is_matched():
    mentions = DomainPatternExtractor().extract(
        "We use the ImageNet Dataset and the CIFAR-10 Benchmark.", ExtractContext()
    )
    assert _surfaces(mentions, "DATASET") == {"ImageNet Dataset", "CIFAR-10 Benchmark"}


def test_mention_offsets_stay_inside_the_text():
    text = "Trained with the Llama-3\nmodel on the New Zealand corpus."
    for m in DomainPatternExtractor().extract(text, ExtractContext()):
        assert 0 <= m.char_start <= len(text), (m.surface_text, m.char_start)
