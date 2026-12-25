import os
import zipfile
from collections import Counter

import pytest

from core.models.intelligence_models import EntityMention
from core.services.extraction.glotlid_runtime import GlotLidRuntime, char_ngrams, fnv1a
from core.services.intelligence.entities.evidence_sources import (
    ASSESSED_KEY, VOTES_KEY, EntityEvidenceRegistry, add_vote, mark_assessed,
)
from core.services.intelligence.entities.gazetteer_source import GazetteerEvidenceSource
from core.services.intelligence.entities.gliner_source import _best_overlap, sample_sentences
from core.services.intelligence.entities.type_resolution import Usage, decide, evidence_support
from core.services.intelligence.gazetteer import Gazetteer, build_geonames, fold
from core.services.intelligence.gliner_runtime import GlinerSpan, greedy_non_overlapping

APP_MODELS = os.path.expanduser("~/.papyrus_data/models")


class _Source:
    def __init__(self, source_id, setting_key="", available=True):
        self.id, self.setting_key, self._available, self.calls = source_id, setting_key, available, 0

    def available(self):
        return self._available

    def identity(self):
        return self.id + "@1"

    def add_votes(self, mentions, texts):
        self.calls += 1


def test_registry_runs_only_switched_on_installed_sources_and_identity_follows():
    registry = EntityEvidenceRegistry()
    gated, missing = _Source("gaz", "use_gazetteer"), _Source("model", "use_model", available=False)
    registry.register(gated)
    registry.register(missing, plugin_id="plugin")
    assert registry.identity({}) == ""
    registry.apply([], {}, {"use_gazetteer": True, "use_model": True})
    assert gated.calls == 1 and missing.calls == 0
    assert registry.identity({"use_gazetteer": True}) != ""
    registry.remove_by_plugin("plugin")
    assert [s.id for s in registry.all()] == ["gaz"]
    with pytest.raises(TypeError):
        registry.register(object())


def _geonames(tmp_path):
    rows = [  # id name ascii alternates lat lon class code country cc2 admin1 a2 a3 a4 population elev dem tz date
        (1, "Tekanto", "Tekanto", "Tekanto", "MX", "31"), (2, "Mérida", "Merida", "Merida,MID", "MX", "31"),
        (3, "Mérida", "Merida", "Emerita", "ES", "57"), (4, "Izamal", "Izamal", "", "MX", "31"),
        (5, "Maya", "Maya", "", "PE", "02"), (6, "Court", "Court", "", "CH", "02"),
    ]
    lines = ["\t".join([str(i), name, ascii_, alts, "0", "0", "P", "PPL", cc, "", a1, "", "", "", "600",
                        "", "0", "tz", "2024-01-01"]) for i, name, ascii_, alts, cc, a1 in rows]
    lines += ["\t".join([str(100 + n), f"Town{n}", f"Town{n}", "", "0", "0", "P", "PPL", "US", "", "01", "", "", "",
                         "0", "", "0", "tz", "2024"]) for n in range(1000)]
    archive = tmp_path / "cities.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("cities500.txt", "\n".join(lines) + "\n")
    (tmp_path / "admin1.txt").write_text("MX.31\tYucatán\tYucatan\t3523050\n", encoding="utf-8")
    (tmp_path / "countries.txt").write_text("#ISO\n" + "\t".join(
        ["MX", "MEX", "484", "MX", "Mexico", "Mexico City", "0", "1000", "NA", ".mx", "MXN", "Peso", "52", "", "", "es",
         "3996063", ""]) + "\n", encoding="utf-8")
    out = tmp_path / "index"
    out.mkdir()
    count = build_geonames({"cities": archive, "admin1": tmp_path / "admin1.txt",
                            "countries": tmp_path / "countries.txt"}, out / "index.sqlite")
    return Gazetteer(str(out)), count


def test_gazetteer_build_folds_accents_and_skips_codes(tmp_path):
    gazetteer, count = _geonames(tmp_path)
    assert count == 1008
    assert {p.country for p in gazetteer.lookup("Merida")} == {"MX", "ES"}
    assert gazetteer.lookup("MID") == []            # IATA code listed as an alternate name
    assert gazetteer.lookup("Yucatan")[0].feature_code == "ADM1"
    assert fold("Te-kanto") == "te kanto" and fold("MÉRIDA") == "merida"


def _mention(surface, sentence, text, kind="PERSON"):
    start = text.index(surface)
    return EntityMention(surface, kind, sentence_id=sentence, char_start=start, char_end=start + len(surface))


def test_gazetteer_votes_need_a_locative_cue_or_a_region_the_document_names(tmp_path):
    texts = {"a": "Tekanto sent a petition.", "b": "Izamal and Mérida answered.", "c": "Maya notaries wrote wills.",
             "d": "The Court ruled; the court agreed.", "e": "They lived in Maya for years."}
    mentions = [_mention("Tekanto", "a", texts["a"]), _mention("Izamal", "b", texts["b"]),
                _mention("Mérida", "b", texts["b"]), _mention("Maya", "c", texts["c"], "NORP"),
                _mention("Court", "d", texts["d"], "ORG"), _mention("Maya", "e", texts["e"], "NORP")]
    source = GazetteerEvidenceSource(_geonames(tmp_path)[0], lambda: "digest")
    source.add_votes(mentions, texts)
    voted = {(m.surface_text, m.sentence_id) for m in mentions if m.metadata.get(VOTES_KEY)}
    # Tekanto, Izamal, Mérida share MX-31; "Maya" (Peru) only after "in"; "Court" is also a lowercase word here.
    assert voted == {("Tekanto", "a"), ("Izamal", "b"), ("Mérida", "b"), ("Maya", "e")}


def test_support_is_a_rate_over_assessed_mentions():
    group = [EntityMention("PD", "LOCATION") for _ in range(100)]
    for mention in group[:3]:
        add_vote(mention, "gliner", "CONCEPT", 1.5, "disease")
    for mention in group[3:]:
        mark_assessed(mention, "gazetteer")
    support = evidence_support(group)
    assert support == {"CONCEPT": 1.5}       # three sampled mentions, not diluted by the other 97
    assert all(ASSESSED_KEY in m.metadata for m in group)


def test_a_consistent_second_model_outvotes_a_repeated_ner_mistake_but_not_usage():
    usage = Usage(20, {"locative": 0.0})
    assert decide(Counter(LOCATION=20), usage, support={"CONCEPT": 1.5})[0] == "CONCEPT"
    assert decide(Counter(LOCATION=20), usage)[0] == "LOCATION"          # nothing installed: unchanged
    people = Usage(20, {"person_before": 0.3})
    assert decide(Counter(LOCATION=20), people, support={"CONCEPT": 1.9})[0] == "PERSON"


def test_place_evidence_lowers_the_locative_bar_and_types_rare_names():
    usage = Usage(10, {"locative": 0.08})
    assert decide(Counter(PERSON=10), usage)[0] == "PERSON"
    assert decide(Counter(PERSON=10), usage, support={"LOCATION": 2.0})[0] == "LOCATION"
    assert decide(Counter(PERSON=1), Usage(1, {}), support={"LOCATION": 2.0})[0] == "LOCATION"
    assert decide(Counter(PERSON=1), Usage(1, {}), support={"LOCATION": 0.5}) is None


def test_gliner_sampling_is_bounded_per_name_and_matches_overlapping_spans():
    texts = {f"s{i}": "Maya notaries wrote." for i in range(50)}
    mentions = [EntityMention("Maya", "NORP", sentence_id=f"s{i}", char_start=0, char_end=4) for i in range(50)]
    assert len(sample_sentences(mentions, texts)) == 2
    spans = [GlinerSpan(0, 13, "organization", 0.7), GlinerSpan(0, 4, "ethnic group", 0.6)]
    assert _best_overlap(mentions[0], spans).label == "ethnic group"
    assert greedy_non_overlapping(spans) == [spans[0]]


def test_fastext_hashing_matches_the_reference_constants():
    assert fnv1a("") == 0x811C9DC5 and fnv1a("a") == 0xE40C292C
    grams = char_ngrams("ab", 2, 5, 1000, 10)
    assert len(grams) == 6 and all(10 <= g < 1010 for g in grams)     # <a ab b> <ab ab> <ab>


@pytest.mark.skipif(not os.path.isfile(os.path.join(APP_MODELS, "language_id", "model.onnx")),
                    reason="GlotLID not installed")
def test_installed_language_model_identifies_hawaiian_and_french():
    runtime = GlotLidRuntime(os.path.join(APP_MODELS, "language_id"))
    assert runtime.detect("Ua hele mai ka poʻe o Hilo i ka ʻaha a ua ʻike lākou i kēia mea.")[0] == "haw"
    assert runtime.detect("Le gouvernement du Canada et la province de l’Ontario sont des partenaires.")[0] == "fra"


def test_codes_all_caps_without_a_name_form_and_cited_authors_get_no_place_vote(tmp_path):
    words = {"Hilo", "HILO", "ALBERT", "TI", "court"}
    assert GazetteerEvidenceSource._candidate(EntityMention("HILO", "UNKNOWN"), words)
    assert not GazetteerEvidenceSource._candidate(EntityMention("ALBERT", "ORG"), words)
    assert not GazetteerEvidenceSource._candidate(EntityMention("TI", "ORG"), words)
    texts = {"a": "As argued in Tekanto 1992: 176, the cah endured.", "b": "Izamal and Mérida answered."}
    mentions = [_mention("Tekanto", "a", texts["a"]), _mention("Izamal", "b", texts["b"]),
                _mention("Mérida", "b", texts["b"])]
    GazetteerEvidenceSource(_geonames(tmp_path)[0], lambda: "").add_votes(mentions, texts)
    assert not mentions[0].metadata.get(VOTES_KEY)


def test_a_citation_after_the_name_cancels_the_locative_reading():
    from core.services.intelligence.entities.type_resolution import usage_profiles, usage_cues
    texts = {f"s{i}": f"As shown in Lockhart {1990 + i}: 12, towns endured." for i in range(4)}
    profile = usage_profiles({"Lockhart"}, texts, usage_cues(None))["Lockhart"]
    assert profile.rates.get("locative", 0) == 0
