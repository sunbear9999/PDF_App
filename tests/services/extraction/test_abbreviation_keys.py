"""Abbreviation keys: run-in lists, column layouts with sub-keys, and what is not a key."""
from types import SimpleNamespace

from core.models.intelligence_models import EntityMention
from core.services.extraction import abbreviation_keys as ak
from core.services.intelligence.entities import abbreviation_names as an
from core.services.intelligence.entities.stream_filter import is_fragment


def block(text, index=0, page=1):
    return SimpleNamespace(block_id=f"p{page}_b{index}", page_num=page, exact_text=text, bbox=[0, 0, 100, 20])


def test_run_in_list_across_blocks_keeps_each_key_on_its_block():
    blocks = [block("Abbreviations: AD, Alzheimer’s disease; BBB, blood–brain\n", 0),
              block("barrier; BDNF, brain-derived neurotrophic factor; GLP-1, glucagon-\nlike peptide-1.", 1),
              block("1. Introduction", 2)]
    found = ak.find(blocks)
    assert [(e.key, e.name) for e in found] == [("AD", "Alzheimer’s disease"), ("BBB", "blood–brain barrier"),
                                               ("BDNF", "brain-derived neurotrophic factor"), ("GLP-1", "glucagon-like peptide-1")]
    by_id = {b.block_id: b for b in blocks}
    assert all(by_id[e.block_id].exact_text[e.char_start:e.char_end] == e.key for e in found)


def test_columns_with_sub_keys_and_wrapped_names():
    intro = block("The following abbreviations for archives are used in the Notes:", 0, page=5)
    stored = [intro, block("AGN ", 1, 5), block("ANEY ", 2, 5), block("TI \nTestaments of Ixil", 3, 5)]
    lines = {5: [(46, 10, 20, "The following abbreviations for archives are used in the Notes:"),
                 (48, 40, 60, "AGN"), (210, 38, 58, "Archivo General de la Nación, Mexico City"),
                 (210, 70, 90, "-T"), (330, 70, 90, "Tierras"),
                 (55, 100, 120, "ANEY"), (220, 98, 118, "Archivo Notarial del Estado de"),
                 (220, 125, 145, "Yucatán"),
                 (298, 160, 180, "TI"), (399, 160, 180, "Testaments of Ixil [cited by num-"),
                 (399, 185, 205, "ber]"),
                 (46, 260, 280, "This chapter describes the history of the archives in great detail.")]}
    found = {e.key: e for e in ak.find(stored, page_lines=lambda page: lines.get(page, []))}
    assert set(found) == {"AGN", "AGN-T", "ANEY", "TI"}
    assert found["AGN-T"].name == "Archivo General de la Nación, Mexico City – Tierras"
    assert found["ANEY"].name == "Archivo Notarial del Estado de Yucatán"
    assert found["TI"].name == "Testaments of Ixil" and found["TI"].block_id == "p5_b3"


def test_glossaries_prose_and_capitalised_words_are_not_keys():
    table = [block("Glossary of Maya terms and abbreviations used", 0),
             block("LAND house plot solar\nFLORA palm for roofs\nFAUNA bees beehives\nNOTE see below", 1)]
    assert ak.find(table) == []
    assert not ak.is_key("APPENDIX") and ak.is_key("ANEY") and ak.is_key("GLP-1") and not ak.is_key("Spain")


def test_keys_name_and_type_their_mentions_and_win_over_overlaps():
    rows = [{"artifact_id": "k1", "exact_text": "TI", "metadata": {"name": "Testaments of Ixil"}},
            {"artifact_id": "k2", "exact_text": "AGN", "metadata": {"name": "Archivo General de la Nación"}},
            {"artifact_id": "k3", "exact_text": "AGN-T", "metadata": {"name": "Archivo General de la Nación – Tierras",
                                                                     "parent_key": "AGN"}},
            {"artifact_id": "k4", "exact_text": "BDNF", "metadata": {"name": "brain-derived neurotrophic factor"}}]
    extractor = an.KeyExtractor(rows)
    found = {m.surface_text: m for m in extractor.extract("SOURCES: TI: 15; AGN-T, 1359, 5; AGN; BDNF levels; TIP")}
    assert set(found) == {"TI", "AGN-T", "AGN", "BDNF"}
    assert (found["TI"].entity_type, found["AGN"].entity_type, found["AGN-T"].entity_type,
            found["BDNF"].entity_type) == ("WORK", "ORG", "ORG", "CONCEPT")
    other = EntityMention("AGN-T, 1359", "ORG", sentence_id="s", char_start=17, char_end=28)
    name = EntityMention("Testaments of Ixil", "PERSON", sentence_id="t", char_start=0, char_end=18)
    keyed = [m for m in found.values()]
    for m in keyed:
        m.sentence_id = "s"
    merged = an.merge([other, name], keyed)
    assert other not in merged and name in merged
    assert (name.entity_type, name.normalized_key) == (found["TI"].entity_type, found["TI"].normalized_key)


def test_ocr_fragments_are_not_names():
    assert is_fragment("Vv Vv") and is_fragment("V Vv") and is_fragment("E")
    assert not is_fragment("TI") and not is_fragment("Ixil") and not is_fragment("Li Po") and not is_fragment("Bo Xu")


def test_initials_accept_compound_terms_but_not_unrelated_rows():
    assert ak.initials_match("FOS", "fructooligosaccharides") and ak.initials_match("UPFs", "ultra-processed foods")
    assert ak.initials_match("CBC", "Book of Chilam Balam of Chumayel")
    assert not ak.initials_match("LAND", "house plot solar") and not ak.initials_match("FLORA", "palm for roofs")
