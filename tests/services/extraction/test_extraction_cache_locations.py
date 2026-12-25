"""Cached extraction results must keep source locations (Phase 2 anchors).

Before the fix, dates were cached without ``location`` and citation
locations came back as plain dicts, so every artifact synced from cache lost
its page, block and character offsets.
"""
from core.models.extraction_models import (
    BibliographyEntry, CitationIndex, CitationResolution, ExtractedDate, ExtractionProvenance,
    InTextCitation, SourceLocation,
)
from core.services.extraction.document_extraction_service import DocumentExtractionService as DES

LOC = SourceLocation(doc_id="s1", page_num=3, block_id="s1_p3_b2", char_start=10, char_end=14)
PROV = ExtractionProvenance("x", "1", "p", "regex", confidence=0.8)


def test_date_round_trip_keeps_location_and_confidence():
    date = ExtractedDate("d1", "s1", "1999", "1999", location=LOC, provenance=PROV)
    restored = DES._dict_to_date(DES._date_to_dict(date))
    assert restored.location == LOC
    assert restored.provenance.confidence == 0.8


def test_citation_round_trip_keeps_typed_locations():
    index = CitationIndex(
        doc_id="s1",
        bibliography_entries=[BibliographyEntry("e1", "s1", "Smith 2018", location=LOC)],
        in_text_citations=[InTextCitation("c1", "s1", "(Smith, 2018)", location=LOC,
                                          provenance=PROV)],
        citation_resolutions=[CitationResolution(
            "c1", "author_year", "accepted", target_entry_id="e1",
            confidence=0.8, margin=0.4, candidate_entry_ids=["e1"],
            score_breakdown={"author_year_combined": 0.8},
            reason="author+year matched",
        )],
    )
    restored = DES._dict_to_citation_index(DES._citation_index_to_dict(index), "s1")
    assert restored.in_text_citations[0].location == LOC
    assert restored.in_text_citations[0].provenance.confidence == 0.8
    assert restored.bibliography_entries[0].location.block_id == "s1_p3_b2"
    assert restored.citation_resolutions[0].target_entry_id == "e1"
    assert restored.citation_resolutions[0].margin == 0.4
