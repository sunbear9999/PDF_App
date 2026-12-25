"""What an evaluation says, and that earlier results are neither lost nor replaced behind the user's back."""
import os
import re

import pytest

from core.evaluation import journal_data as J
from core.evaluation import score_record
from core.evaluation import source_checks as C
from core.evaluation.offline_source_evaluator import OfflineSourceEvaluator
from core.registries.source_scoring_registry import BaseScoringMetric, MetricResult, ScoringMetricDefinition

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WAKEFIELD = "https://doi.org/10.1016/S0140-6736(97)11096-0"
OLD = {"source_score": 40, "score_computed_at": "2026-01-01T00:00:00+00:00", "score_ledger": [
    {"metric_id": "doi", "label": "DOI Presence", "points": 15, "max_points": 15, "reasoning": "Valid DOI found: 10.1038/x"},
    {"metric_id": "venue", "label": "Venue Quality", "points": 60, "max_points": 60, "reasoning": "SCImago SJR quartile Q1 journal: Nature"},
    {"metric_id": "predatory", "label": "Predatory Journal Check", "points": -50, "max_points": 0, "reasoning": "FLAG"}]}


@pytest.fixture(scope="module")
def evaluator():
    return OfflineSourceEvaluator(J.JournalData(os.path.join(ROOT, "assets", J.FOLDER)))


def evaluate(evaluator, doi="10.1000/unknown", journal="", issns=(), citations=()):
    result = evaluator.run_scoring("paper.pdf", doi, journal, True, True, list(citations), issns)
    return result, {row.metric_id: row for row in result.ledger}


@pytest.mark.parametrize("journal", ["Nature", "Science", "PLOS ONE", "A Journal Nobody Has Heard Of", "Aging", ""])
def test_the_journal_never_changes_the_result(evaluator, journal):
    result, rows = evaluate(evaluator, journal=journal)
    assert result.score == 100 and not result.needs_manual_review
    for name in ("journal", "doaj", "core_list", "citation_figures"):
        assert rows[name].points == rows[name].max_points == 0
    text = " ".join(row.reasoning for row in result.ledger).lower()
    assert "predatory" not in text and "quartile" not in text and not re.search(r"\bq[1-4]\b", text)


def test_not_listed_is_not_a_judgment(evaluator):
    _result, rows = evaluate(evaluator, journal="A Journal Nobody Has Heard Of")
    assert rows["journal"].status == rows["doaj"].status == J.NOT_FOUND
    for name in ("journal", "doaj", "core_list", "citation_figures"):
        assert C.NEUTRAL in rows[name].reasoning


def test_ambiguous_names_are_listed_and_not_looked_up_further(evaluator):
    _result, rows = evaluate(evaluator, journal="Aging")
    assert rows["journal"].reasoning.count("ISSN") > 2
    assert {rows[name].status for name in ("journal", "doaj", "core_list", "citation_figures")} == {J.AMBIGUOUS}


def test_a_retraction_sets_the_result_to_zero(evaluator):
    result, rows = evaluate(evaluator, WAKEFIELD, "The Lancet")
    assert result.is_retracted and result.score == 0 and rows["notices"].status == J.RETRACTED
    assert "2010-02-06" in rows["notices"].reasoning


def test_reinstated_and_corrected_papers_keep_their_result(evaluator, monkeypatch):
    for natures, status in ((("retraction", "reinstatement"), J.REINSTATED), (("correction",), J.NOTED),
                            (("expression of concern",), J.NOTED)):
        notices = [J.Notice(nature, f"201{n}-01-01", "", "", n) for n, nature in enumerate(natures)]
        monkeypatch.setattr(evaluator.data, "notices", lambda _doi, found=notices: J.Lookup(J.FOUND, "doi", found))
        result, rows = evaluate(evaluator)
        assert result.score == 100 and not result.is_retracted and result.status == rows["notices"].status == status


def test_missing_details_unavailable_data_and_no_match_are_three_things(evaluator, tmp_path):
    away = OfflineSourceEvaluator(J.JournalData(str(tmp_path)))
    none, no_file, no_match = (evaluate(*case)[1]["notices"] for case in ((evaluator, ""), (away,), (evaluator,)))
    assert (none.status, no_file.status, no_match.status) == (J.NO_INPUT, J.UNAVAILABLE, J.CLEAR)
    assert "No notice found" in no_match.reasoning and evaluator.data.versions()["retractions"] in no_match.reasoning
    assert "No notice" not in none.reasoning + no_file.reasoning


def test_cited_retractions_are_told_without_a_penalty(evaluator):
    cited = [{"doi": WAKEFIELD, "title": "MMR"}, {"doi": WAKEFIELD.lower()}, {"doi": "10.1000/fine"}, {"title": "No DOI"}]
    result, rows = evaluate(evaluator, citations=cited)
    assert result.score == 100 and not result.is_retracted
    assert rows["cited_papers"].status == C.CITES_RETRACTED and rows["cited_papers"].reasoning.startswith("2 of 4")


def test_a_plugin_metric_with_the_earlier_interface_still_works(evaluator):
    class Old(BaseScoringMetric):
        metric_id, label, max_points = "old", "Old", 40

        def compute(self, pdf_path, doi, journal, has_meta, has_references, extracted_citations, db_conn):
            return MetricResult("old", "Old", 0, 40, f"{doi} {db_conn}")

    class Broken(Old):
        def compute(self, *_args):
            raise RuntimeError("boom")

    own = OfflineSourceEvaluator(evaluator.data)
    own._registry.register(ScoringMetricDefinition("old", "Old", "", Old, "p"))
    own._registry.register(ScoringMetricDefinition("broken", "Broken", "", Broken, "p"))
    result, rows = evaluate(own)
    assert result.score == 50 and rows["old"].reasoning == "10.1000/unknown None" and "boom" in rows["broken"].reasoning


# --- kept results -------------------------------------------------------------------------------

def test_results_of_the_earlier_method_are_outdated_and_readable():
    record = score_record.read(OLD)
    assert record.method == 1 and record.score == 40 and len(record.ledger) == 3
    assert record.inputs == {"doi": "10.1038/x", "journal": "Nature"}
    assert "earlier method" in record.outdated_reason({}) and score_record.short_text(OLD) == "outdated"


def test_a_new_result_keeps_the_one_it_replaces():
    properties = {**OLD, "title": "kept"}
    new = dict(score=100, ledger=[], status="clear", data={"openalex": "2026-10-14"}, inputs={})
    score_record.store(properties, **new)
    assert properties["title"] == "kept" and properties["score_history"] == [OLD]
    score_record.store(properties, **new)
    assert len(properties["score_history"]) == 1, "the same result again is not history"
    record = score_record.read(properties)
    assert record.outdated_reason({"openalex": "2026-10-14"}) == "" == record.outdated_reason({"openalex": ""})
    assert "Newer" in record.outdated_reason({"openalex": "2027-01-01"})
    assert score_record.short_text(properties) == "100%"
