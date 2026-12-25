"""Numeric dates take the day/month order the document itself shows; no guessed days."""
from types import SimpleNamespace

from core.services.extraction.numeric_dates import convention, resolve


def _dates(*raws):
    return [SimpleNamespace(exact_text=r, normalized_date=r, certainty="ambiguous", metadata={"precision": "unresolved"})
            for r in raws]


def test_unambiguous_dates_resolve_by_their_numbers():
    dates = _dates("11-28-1765", "28/11/1765", "13-13-1765")
    resolve(dates)
    assert [d.normalized_date for d in dates[:2]] == ["1765-11-28", "1765-11-28"]
    assert dates[0].certainty == "confirmed" and dates[0].metadata["precision"] == "day"
    assert dates[2].normalized_date == "13-13-1765"           # not a date: left for review


def test_ambiguous_dates_follow_a_clear_document_convention():
    dates = _dates("11-28-1765", "10-15-1765", "1-26-1766", "4-2-1647")
    resolve(dates)
    assert dates[3].normalized_date == "1647-04-02" and dates[3].certainty == "inferred"
    assert "3 unambiguous dates" in dates[3].metadata["date_order_basis"]


def test_without_a_convention_only_the_year_is_kept_and_review_stays():
    dates = _dates("4-2-1647", "11-28-1765", "28-11-1765")
    resolve(dates)
    assert dates[0].normalized_date == "1647" and dates[0].certainty == "ambiguous"
    assert dates[0].metadata["precision"] == "year"
    assert convention(["11-28-1765", "10-15-1765", "1-26-1766", "28-11-1765"]) == (None, 3)   # 3 of 4 < 80 %
