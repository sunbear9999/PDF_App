"""Gold-annotation gates for deterministic extraction (Phase 4, Slice A).

The synthetic furniture PDF always runs. Real-PDF gold files run only when
their PDF is available locally (``PAPYRUS_EVAL_PDF_ROOT`` or the repository
root) and are skipped explicitly otherwise; PDFs are never fabricated.
Floors live in ``tests/fixtures/intelligence/extraction_gold_gates.json``.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.extraction_eval import corpus, synthetic_pdfs
from tools.extraction_eval import gold as gold_io
from tools.extraction_eval.observations import Observation, Span, iou, span_text
from tools.extraction_eval.scoring import aggregate, score_document

GATES = json.loads((corpus.GOLD_DIR.parent / "extraction_gold_gates.json").read_text())
REAL_GOLD = sorted(corpus.GOLD_DIR.glob("*.json"))


@pytest.fixture(scope="module")
def runner():
    from tools.extraction_eval.pipeline_run import ExtractionRunner
    return ExtractionRunner()


@pytest.fixture(scope="module")
def synthetic(runner, tmp_path_factory):
    directory = tmp_path_factory.mktemp("synthetic")
    path, payload = synthetic_pdfs.build(directory)
    gold_file = directory / "gold.json"
    gold_file.write_text(json.dumps(payload))
    result = runner.run(path)
    return result, gold_io.load(gold_file, result.blocks)


def test_synthetic_gold_resolves_against_the_parsed_pdf(synthetic):
    result, doc = synthetic
    assert doc.errors == []
    assert doc.evidence() == "adjudicated"
    for item in doc.items:
        if item.observation.kind != "sentence":
            assert " ".join(span_text(result.blocks, item.observation.spans).split()) == item.observation.text


def test_synthetic_scores_meet_recorded_floors(synthetic):
    result, doc = synthetic
    _assert_floors(score_document(doc, result.observations), GATES["synthetic"])


def test_harness_observations_reconstruct_from_raw_spans(synthetic):
    """Regression: the acronym expansion "ranked choice voting (RCV)" was once
    anchored at the start of the captured words ("We argue that ranked")."""
    result, _doc = synthetic
    for row in result.observations:
        if row.kind in {"entity_mention", "date", "citation_mark"} and row.spans:
            assert " ".join(span_text(result.blocks, row.spans).split()) == " ".join(row.text.split())


def test_link_scores_penalize_missing_markers_and_extra_destinations():
    from tools.extraction_eval.scoring import _link_scores
    expected = [Observation("note_marker", "endnote", "1", attrs={"targets": ["1. First note"]}),
                Observation("note_marker", "endnote", "2", attrs={"targets": ["2. Second note"]})]
    predicted = [Observation("note_marker", "endnote", "1", attrs={"targets": ["1. First note text", "3. Wrong note"]})]
    score = _link_scores(expected, predicted, [(expected[0], predicted[0])])
    assert score == {"gold": 2, "predicted": 2, "correct": 1, "precision": 0.5, "recall": 0.5, "f1": 0.5}


def test_aggregate_keeps_link_scores_and_style_breakdown():
    gold = [
        Observation("citation_mark", "author_year", "(Smith, 2020)",
                    [Span("b", 0, 13, 0)], attrs={"targets": ["Smith. First"]}),
        Observation("citation_mark", "numeric", "[2]", [Span("b", 20, 23, 0)],
                    attrs={"targets": ["2. Second"]}),
    ]
    predicted = [
        Observation("citation_mark", "author_year", "(Smith, 2020)",
                    [Span("b", 0, 13, 0)], attrs={"targets": ["Smith. First work"]}),
        Observation("citation_mark", "numeric", "[2]", [Span("b", 20, 23, 0)],
                    attrs={"targets": []}),
    ]
    report = score_document(_doc(gold, {"citation_mark": "all"}), predicted)
    links = aggregate([report])["dev"]["kinds"]["citation_mark"]
    assert links["links"] == {
        "gold": 2, "predicted": 1, "correct": 1,
        "precision": 1.0, "recall": 0.5, "f1": 0.6667,
    }
    assert links["link_styles"]["author_year"]["f1"] == 1.0
    assert links["link_styles"]["numeric"]["recall"] == 0.0


def test_argument_diagnostics_do_not_credit_overlong_sentence_predictions():
    gold = [Observation("argument_unit", "claim", "Short clause", [Span("b", a, a+10, 0)])
            for a in (0, 200, 300)]
    predicted = [Observation("argument_unit", "claim", "An overlong sentence", [Span("b", 0, 100, 0)]),
                 Observation("sentence", "paragraph", "Unclassified sentence", [Span("b", 200, 250, 0)])]
    row = score_document(_doc(gold, {"argument_unit": "all"}), predicted)["kinds"]["argument_unit"]
    assert row["precision"] == row["recall"] == 0
    assert row["diagnostics"]["counts"] == {
        "span_extent_or_competing_match": 1, "sentence_without_argument": 1, "sentence_coverage_gap": 1}


@pytest.mark.parametrize("gold_file", REAL_GOLD, ids=lambda p: p.stem)
def test_real_pdf_gold(gold_file, runner):
    source = json.loads(gold_file.read_text())["source"]
    pdf = corpus.find_pdf(source, corpus.pdf_roots())
    if pdf is None:
        pytest.skip(f"Local evaluation PDF {source} is not available")
    result = runner.run(pdf)
    doc = gold_io.load(gold_file, result.blocks)
    assert doc.errors == [], doc.errors[:10]
    floors = GATES.get(doc.split, {})
    if doc.evidence() == "adjudicated" and floors:
        _assert_floors(score_document(doc, result.observations), floors)


def _assert_floors(report, floors):
    failures = []
    for kind, metrics in floors.items():
        row = report["kinds"].get(kind)
        assert row is not None, f"{kind} is not covered by the gold"
        for metric, floor in metrics.items():
            if metric == "max_junk_rate":
                value = (row.get("junk") or {}).get("rate", 0.0)
                if value > floor:
                    failures.append(f"{kind} junk {value} > {floor}")
            elif row[metric] < floor:
                failures.append(f"{kind} {metric} {row[metric]} < {floor}")
    assert not failures, failures


# --------------------------------------------------------------- unit level

def _blocks(**texts):
    return {bid: SimpleNamespace(block_id=bid, page_num=0, exact_text=text) for bid, text in texts.items()}


def _doc(items, coverage):
    return gold_io.GoldDocument(source="x", split="dev", status="adjudicated", coverage=coverage,
                                items=[gold_io.GoldItem(o, status="adjudicated") for o in items])


def test_iou_and_one_to_one_matching_count_mislabels_and_misses():
    gold = [Observation("entity_mention", "PERSON", "Ann Lee", [Span("b", 0, 7, 0)]),
            Observation("entity_mention", "ORG", "Acme", [Span("b", 20, 24, 0)])]
    predicted = [Observation("entity_mention", "ORG", "Ann Lee", [Span("b", 0, 7, 0)]),
                 Observation("entity_mention", "PERSON", "Ann", [Span("b", 0, 3, 0)]),
                 Observation("entity_mention", "LOCATION", "Nowhere", [Span("b", 40, 47, 0)])]
    row = score_document(_doc(gold, {"entity_mention": "all"}), predicted)["kinds"]["entity_mention"]
    assert row["counts"]["matched"] == 1 and row["counts"]["label_correct"] == 0
    assert row["confusion"] == {"PERSON → ORG": 1}
    assert row["precision"] == pytest.approx(1 / 3, abs=1e-3) and row["recall"] == 0.5
    assert iou([Span("b", 0, 10)], [Span("b", 5, 15)]) == pytest.approx(5 / 15)


def test_output_outside_coverage_is_not_a_false_positive_and_junk_is_counted():
    furniture = Observation("furniture", "copyright", "(c) 2020", [Span("f", 0, 8, 0)])
    gold = [furniture, Observation("date", "event", "In 1999", [Span("b", 0, 7, 0)])]
    predicted = [Observation("date", "event", "In 1999", [Span("b", 0, 7, 0)]),
                 Observation("date", "copyright", "2020", [Span("f", 4, 8, 0)]),
                 Observation("date", "event", "2001", [Span("b", 0, 4, 3)])]
    doc = _doc(gold, {"furniture": "all", "date": [0]})
    row = score_document(doc, predicted)["kinds"]["date"]
    assert row["counts"]["predicted"] == 2  # the page-3 date is outside coverage
    assert row["junk"]["artifacts"] == 1
    totals = aggregate([score_document(doc, predicted)])["dev"]["kinds"]["date"]
    assert totals["junk_rate"] == 0.5


def test_gold_items_resolve_by_text_and_report_ambiguity(tmp_path):
    blocks = _blocks(b1="In 1999 and again in 1999.", b2="Smith v. Jones")
    payload = {"schema": gold_io.SCHEMA, "source": "x.pdf", "split": "dev", "status": "draft",
               "coverage": {"date": "all", "entity_mention": "all"},
               "items": [{"kind": "date", "label": "event", "text": "1999"},
                         {"kind": "date", "label": "event", "text": "1999", "occurrence": 1},
                         {"kind": "entity_mention", "label": "PERSON", "text": "Smith v. Jones"}]}
    path = tmp_path / "gold.json"
    path.write_text(json.dumps(payload))
    doc = gold_io.load(path, blocks)
    assert len(doc.items) == 2 and any("2 occurrences" in e for e in doc.errors)
    assert doc.items[0].observation.spans == [Span("b1", 21, 25, 0)]
    assert doc.evidence() == "provisional"
