from __future__ import annotations

import pytest

from plugins.historical_archives.models import ArchiveQuery, ArchiveResult
from plugins.historical_archives.services.query_language import (
    build_structured_expression,
    interpret_query,
    normalize_boolean_expression,
)
from plugins.historical_archives.services.query_planner import QueryPlanner
from plugins.historical_archives.services.ranking import LocalRanker, ResultDeduplicator


def result(key, title, ocr="", date="1903"):
    return ArchiveResult(
        provider_id="test",
        provider_record_id=key,
        result_type="newspaper",
        title=title,
        persistent_url=f"https://example.org/{key}",
        ocr_snippet=ocr,
        date=date,
    )


def test_query_expansion_is_bounded_visible_and_deterministic():
    query = ArchiveQuery(original_query="railroad derailment")
    first = QueryPlanner(max_variants=5).expand(query)
    second = QueryPlanner(max_variants=5).expand(query)
    assert first == second
    assert len(first) <= 5
    assert first[0].reason == "Original query"
    assert any("Historical term" in item.reason for item in first)


def test_local_ranking_explains_exact_and_fuzzy_matches():
    query = ArchiveQuery(original_query="railroad wreck")
    exact = result("1", "Railroad wreck at Marble", "cars left the track")
    weak = result("2", "County notices", "routine meeting minutes")
    ranked = LocalRanker().rank([weak, exact], query)
    assert ranked[0] is exact
    assert "Exact phrase found" in exact.match_reasons
    assert exact.local_score > weak.local_score


def test_duplicate_detection_marks_but_does_not_hide():
    first = result("1", "Report", date="1903-01-01")
    second = result("2", "Report", date="1903-01-01")
    first.persistent_url = ""
    second.persistent_url = ""
    output = ResultDeduplicator().mark([first, second])
    assert len(output) == 2
    assert output[1].duplicate_of == output[0].provider_key


def test_boolean_query_language_and_structured_fields():
    assert normalize_boolean_expression('"Chair Creek" x') == '"Chair Creek" AND x'
    assert normalize_boolean_expression("(x OR y) AND NOT z") == "( x OR y ) AND NOT z"
    expression = build_structured_expression(ArchiveQuery(
        original_query="wreck OR derailment",
        exact_phrase="Chair Creek",
        all_words="railroad report",
        any_words="washout landslide",
        excluded_words="modern",
    ))
    assert '"Chair Creek"' in expression
    assert "(railroad AND report)" in expression
    assert "(washout OR landslide)" in expression
    assert "NOT modern" in expression
    with pytest.raises(ValueError):
        normalize_boolean_expression("x AND")


def test_natural_query_infers_api_filters_without_losing_keywords():
    interpreted = interpret_query(ArchiveQuery(
        original_query="Colorado newspapers between 1900 and 1910",
        raw_query="Colorado newspapers between 1900 and 1910",
    ))
    assert interpreted.query.original_query == "*"
    assert interpreted.query.location == "Colorado"
    assert interpreted.query.result_type == "newspaper"
    assert interpreted.query.date_from == "1900"
    assert interpreted.query.date_to == "1910"
    assert interpreted.inferred == (
        "Type: newspaper", "Place: Colorado", "Dates: 1900–1910",
    )
