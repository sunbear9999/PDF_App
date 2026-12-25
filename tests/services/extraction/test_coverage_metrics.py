from collections import Counter
from types import SimpleNamespace

from tools.extraction_eval.coverage import hygiene, surface_coverage
from tools.extraction_eval.observations import Observation, Span
from tools.extraction_eval.pipeline_run import RunResult
from tools.extraction_eval.scale_check import compare


def _block(block_id, text, block_type="paragraph", region="body"):
    return SimpleNamespace(block_id=block_id, exact_text=text, block_type=block_type,
                           structure={"region": region}, furniture_spans=[], page_num=0)


def _mention(text, label, block_id, start, cluster, extractor="general_ner", key=None):
    return Observation("entity_mention", label, text, [Span(block_id, start, start + len(text), 0)],
                       {"cluster": cluster, "extractor": extractor, "normalized_key": key or text.lower()})


def _run(blocks, mentions):
    return RunResult("doc.pdf", "sha", {b.block_id: b for b in blocks}, mentions)


def test_coverage_counts_unrecorded_occurrences_by_region():
    body = _block("b1", "Ixil lies inland. Later Ixil grew. MÉRIDA and Merida traded.")
    note = _block("b2", "On Ixil see the archive.", "endnote", "notes")
    biblio = _block("b3", "Ixil Archive. 1990.", "bibliography")
    mentions = [_mention("Ixil", "LOCATION", "b1", 0, "ixil"),
                _mention("Mérida", "LOCATION", "b1", 46, "merida")]
    report = surface_coverage(_run([body, note, biblio], mentions))
    assert report["occurrences"] == 5  # 2 Ixil + MÉRIDA + Merida in body, 1 Ixil in note; bibliography skipped
    assert report["covered"] == 2
    assert report["by_region"]["note"] == {"occurrences": 1, "covered": 0, "recall": 0.0}


def test_propagated_only_entities_do_not_define_surfaces():
    block = _block("b1", "Pedro met Pedro.")
    mentions = [_mention("Pedro", "PERSON", "b1", 0, "pedro", extractor="known_surface")]
    assert surface_coverage(_run([block], mentions))["occurrences"] == 0


def test_shared_surface_counts_for_any_but_not_same_entity():
    block = _block("b1", "Cacalchen and Cacalchen.")
    mentions = [_mention("Cacalchen", "LOCATION", "b1", 0, "c-loc"),
                _mention("Cacalchen", "NORP", "b1", 14, "c-norp")]
    report = surface_coverage(_run([block], mentions))
    assert (report["covered"], report["unambiguous"], report["covered_same"]) == (2, 0, 0)


def test_hygiene_flags_split_keys_labels_values_and_lowercase():
    block = _block("b1", "x")
    mentions = [_mention("Maya", "NORP", "b1", 0, "m1"), _mention("Maya", "PERSON", "b1", 0, "m2"),
                _mention("cah", "PRODUCT", "b1", 0, "c"), _mention("Table 7.4", "PRODUCT", "b1", 0, "t"),
                _mention("today", "DATE", "b1", 0, "d")]
    report = hygiene(_run([block], mentions))
    assert (report["split_keys"], report["lowercase_proper"], report["label_leaks"],
            report["value_type_mentions"]) == (1, 1, 1, 1)


def test_scale_compare_reports_type_flips():
    alone = {"maya": Counter(NORP=5), "ixil": Counter(LOCATION=3)}
    inside = {"maya": Counter(PERSON=9, NORP=2), "ixil": Counter(LOCATION=4)}
    report = compare(alone, inside, examples=True)
    assert report["type_stability"] == 0.5
    assert report["flips"] == [("maya", "NORP", "PERSON")]
    assert report["mention_ratio"] == round(15 / 8, 4)
