"""Reading ranges: more concepts first, then strength, then the shortest span; partial coverage kept."""
from core.services.intelligence.reading_list.models import (
    ConceptTerm, Hit, ReadingListRequest, UNIT_PAGE, strength)
from core.services.intelligence.reading_list.windows import rank_ranges, term_strength


def hit(term, unit, score=1.0, threshold=0.65, source="s1", ident=None, section=""):
    return Hit(term=term, kind="rag_chunk", artifact_id=ident or f"{source}-{term}-{unit}-{score}", source_id=source,
               unit=unit, unit_kind=UNIT_PAGE, score=score, threshold=threshold, section=section)


def spans(ranges):
    return [(r["source_id"], r["start"], r["end"], tuple(r["terms"])) for r in ranges]


def test_strength_is_measured_from_each_terms_threshold():
    assert strength(hit(0, 1, score=0.65, threshold=0.65)) == 0.5
    assert strength(hit(0, 1, score=1.0, threshold=0.65)) == 1.0
    assert strength(hit(0, 1, score=1.0, threshold=1.0)) == 1.0           # exact entity name
    assert round(term_strength([0.6, 0.6, 0.6]), 2) == 0.64                 # +0.02 per repeat
    assert term_strength([0.95] * 20) == 1.0                                # capped


def test_more_terms_beat_repeats_and_shorter_spans_win_ties():
    hits = [hit(0, 3), hit(0, 3, ident="again"), hit(0, 4), hit(0, 5),     # term 0 alone, repeated
            hit(0, 40), hit(1, 41), hit(1, 50)]                              # both terms on pp. 41-42
    ranges = rank_ranges(hits, max_span=5)
    assert spans(ranges)[0] == ("s1", 40, 41, (0, 1))
    single = [r for r in ranges if r["terms"] == [0]]
    assert single and single[0]["start"] == 3 and single[0]["span"] <= 3     # partial coverage still listed


def test_a_short_range_suppresses_the_longer_one_around_it():
    hits = [hit(0, 10), hit(1, 11), hit(0, 18), hit(1, 19)]
    ranges = rank_ranges(hits, max_span=12)
    assert [(r["start"], r["end"]) for r in ranges if r["terms"] == [0, 1]] == [(10, 11), (18, 19)]


def test_min_unique_terms_span_limit_sources_and_sections():
    hits = [hit(0, 1), hit(1, 9), hit(0, 2, source="s2"), hit(1, 2, source="s2")]
    assert spans(rank_ranges(hits, max_span=5, min_unique_terms=2)) == [("s2", 2, 2, (0, 1))]
    assert spans(rank_ranges(hits, max_span=9, min_unique_terms=2))[0] == ("s2", 2, 2, (0, 1))
    sectioned = [hit(0, 1, section="Ch. 1 > A"), hit(1, 2, section="Ch. 2")]
    assert rank_ranges(sectioned, max_span=5, min_unique_terms=2, snap_to_section=True) == []
    assert rank_ranges(sectioned, max_span=5, min_unique_terms=2)[0]["start"] == 1


def test_unplaced_hits_are_ignored_and_best_hit_is_recorded():
    hits = [hit(0, None), hit(0, 7, score=0.9), hit(0, 7, score=0.7, ident="weak")]
    [only] = rank_ranges(hits, max_span=3)
    assert only["best"]["0"]["score"] == 0.9 and only["jump_artifact_id"] != "weak"


def test_request_validation_bounds_values_and_round_trips():
    request = ReadingListRequest(terms=[ConceptTerm(" RCV "), ConceptTerm("rcv"), ConceptTerm("turnout", "general", 2.0)],
                                 threshold=0.1, max_span=999, min_unique_terms=9, regions=["bogus"]).validated()
    assert [t.text for t in request.terms] == ["RCV", "turnout"]
    assert request.threshold == 0.30 and request.max_span == 50 and request.min_unique_terms == 2
    assert request.terms[1].threshold == 1.0 and request.regions == ["body", "appendix"]
    assert ReadingListRequest.from_dict(request.to_dict()) == request
    try:
        ReadingListRequest(terms=[ConceptTerm("  ")]).validated()
    except ValueError as error:
        assert "at least one concept" in str(error)
    else:
        raise AssertionError("empty request accepted")
