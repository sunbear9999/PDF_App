"""Generalization cases: identical numbers can have different document roles."""
from collections import Counter

import fitz
import pytest

from core.models.extraction_models import DocumentBlock, ExtractionProvenance
from core.registries.pattern_detector_registry import PatternDetectorRegistry
from core.services.extraction.source_normalization import prepare_blocks, SourceNormalizationService
from core.services.extraction.semantic_block_service import SemanticBlockService
from core.services.extraction.section_structure_extractor import SectionStructureExtractor
from core.services.extraction.pdf_layout_parser import PDFLayoutParser
from core.services.extraction.citation_extraction_service import CitationExtractionService
from core.services.extraction.citation_matcher import CitationMatcher
from core.services.extraction.bibliography_extraction_service import BibliographyExtractionService
from core.services.extraction import page_furniture


def block(text, page, index=0, kind="paragraph", **kwargs):
    return DocumentBlock(f"doc_p{page}_b{index}", "doc", page, kind, text, text.lower(), **kwargs)


def prepare(blocks):
    registry = PatternDetectorRegistry()
    registry.seed_builtin_packs()
    semantic = SemanticBlockService(registry)
    return prepare_blocks(blocks, SourceNormalizationService(), semantic, SectionStructureExtractor(semantic))[1]


def citations(blocks):
    return CitationExtractionService(BibliographyExtractionService(), CitationMatcher()).build_citation_index("doc", blocks)


def test_contents_region_does_not_consume_body_after_index_entry():
    blocks = prepare([
        block("Contents", 0), block("Field Studies ........ 1", 0, 1),
        block("Index", 0, 2), block("Notes", 0, 3),
        block("Field Studies", 1, kind="heading", structure={"page_label": "1"}),
        block("The community examined the records and discussed the evidence. "*8, 1, 1),
    ])
    assert blocks[-1].structure["region"] == "body"
    entries = [e for b in blocks for e in b.structure.get("toc_entries", [])]
    assert entries[0]["target_block_id"] == blocks[4].block_id


def test_reference_table_heading_cannot_override_validated_bibliography_bounds():
    blocks = prepare([
        block("References\nSample size\nDonor\nRecipient\nResults", 0),
        block("The study compares measurements across the observed groups.", 0, 1),
        block("References", 1, kind="heading"),
        block("1. Example, A. Measurements of change. Journal (2020).", 1, 1),
        block("2. Author, B. Group observations. Journal (2021).", 1, 2),
        block("Appendix", 2, kind="heading"),
        block("Additional measurements and experimental conditions are described here.", 2, 1),
    ])
    assert [b.structure["region"] for b in blocks] == [
        "body", "body", "references", "references", "references", "appendix", "appendix"]
    assert len(citations(blocks).bibliography_entries) == 2


def test_reference_date_continuation_does_not_override_hanging_indent():
    from core.services.extraction.bibliography_extraction_service import _begins_entry
    assert not _begins_entry("News, December 8, 2025. https://example.org/article",
                             "Author, A. A reported discovery. Daily", at_margin=False)
    assert _begins_entry("Author, B. 2025. Another discovery.",
                         "Journal 3, 12–15.", at_margin=False)


def test_first_line_indented_references_keep_wrapped_authors_years_and_titles():
    lines, xs = [], []
    for author in ("Adams", "Baker", "Carter"):
        lines.extend([f"{author}, A., Example, B., and", "Other, C.", "(2021). A study of change.",
                      "Journal 2, 10–20. doi: 10.1234/example"])
        xs.extend([64, 50, 50, 50])
    b = block("\n".join(lines), 1, kind="bibliography", line_x0=xs, bbox=[50, 50, 300, 700])
    entries = BibliographyExtractionService().segment_entries([b], "doc")
    assert len(entries) == 3
    assert [e.first_author_surname for e in entries] == ["Adams", "Baker", "Carter"]
    assert all(e.year == "2021" and e.reference_number is None and "Other, C." in e.raw_text for e in entries)


def test_number_between_repeated_footer_lines_is_furniture():
    blocks = []
    for page in range(4):
        blocks.extend([block(f"Unique observation {page} describes the experiment.", page, bbox=[50, 100, 450, 650]),
                       block(f"Research Journal\n{page+1}\nexample.org", page, 1, bbox=[50, 760, 450, 780])])
    page_furniture.detect(blocks)
    from core.services.extraction.block_roles import is_furniture
    assert all(is_furniture(b) for b in blocks[1::2])


def test_doi_and_ocr_small_text_are_not_numbered_notes():
    from core.services.extraction.footnote_notes import extract_notes
    blocks = [block("A normal paragraph describing the observations.", 0, font_size=12, bbox=[50, 100, 450, 400]),
              block("859. https://doi.org/10.1234/\nexample", 0, 1, font_size=9, bbox=[50, 700, 450, 730]),
              block("10.1234/example", 1, kind="footnote"),
              block("9 words from a small advertisement", 2, kind="footnote",
                    provenance=ExtractionProvenance("ocr", "1", "ocr", "ocr_layer"))]
    assert extract_notes(blocks, "doc") == []


def test_chapter_running_heads_need_not_span_thirty_percent_of_book():
    blocks = []
    for page in range(80):
        title = f"Regional Survey {page//8}"
        blocks.extend([block(title, page, bbox=[20, 10, 180, 22]),
                       block(f"A unique observation from area {page} describes a different event.", page, 1,
                             bbox=[20, 90, 400, 650])])
    page_furniture.detect(blocks)
    assert all(b.block_type == "header" for b in blocks[::2])
    assert all(not b.furniture_spans for b in blocks[1::2])


def test_page_scoped_notes_preserve_repeated_numbers_and_missing_note_abstains():
    blocks = []
    for page in range(3):
        blocks.append(block("The archive records the event.¹", page, bbox=[20, 100, 400, 200], font_size=12))
        if page < 2:
            blocks.append(block(f"1. Commentary belonging to page {page}.", page, 1, "footnote",
                                bbox=[20, 700, 400, 730], font_size=9))
    index = citations(blocks)
    notes = [e for e in index.bibliography_entries if e.citation_style == "footnote"]
    assert len(notes) == 2
    by_id = {e.entry_id: e for e in notes}
    cite_by_id = {c.citation_id: c for c in index.in_text_citations}
    for match in index.citation_matches:
        assert by_id[match.bibliography_entry_id].location.page_num == cite_by_id[match.in_text_citation_id].location.page_num
    assert len(index.unmatched_in_text_ids) == 1


def test_superscript_reference_is_not_an_affiliation_note():
    blocks = [block("The measured result was robust.¹", 0),
              block("1 University of Somewhere, contact: editor@example.org", 0, 1, "footnote", font_size=8),
              block("1. Example, A. A measured study. Journal 3 (2020).", 2, kind="bibliography")]
    index = citations(blocks)
    assert index.reference_style["style"] == "numeric_citations"
    assert all(e.citation_style != "footnote" for e in index.bibliography_entries)
    assert not index.unmatched_in_text_ids


def test_mixed_document_resolves_superscripts_by_local_note_scope():
    blocks = [block("The first observation needs a comment.¹", 0),
              block("1. Commentary about the observation.", 0, 1, "footnote"),
              block("The later experiment cites prior work.¹", 2),
              block("1. Example, A. A measured study. Journal 3 (2020).", 3, kind="bibliography")]
    index = citations(blocks)
    assert index.reference_style["style"] == "mixed"
    assert [c.reference_role for c in index.in_text_citations] == ["notes", "numeric_citations"]
    entries = {e.entry_id: e for e in index.bibliography_entries}
    assert [entries[m.bibliography_entry_id].citation_style for m in index.citation_matches] == ["footnote", "numbered"]


def test_single_endnote_scope_never_crosses_an_explicit_chapter_boundary():
    blocks = [block("A different statement appears here.¹", 4, structure={"chapter_scope": "chapter:2"}),
              block("Chapter 1", 8, kind="endnote", structure={"region": "notes"}),
              block("1. Commentary for the first chapter.", 8, 1, "endnote", structure={"region": "notes"})]
    index = citations(blocks)
    assert not index.citation_matches
    assert len(index.unmatched_in_text_ids) == 1


def test_chapter_scopes_preserve_note_one_and_resolve_without_sequence_shift():
    blocks = [block("This statement follows the evidence.¹", 1, structure={"chapter_scope": "chapter:1"}),
              block("A second statement differs.¹", 4, structure={"chapter_scope": "chapter:2"}),
              block("Chapter 1", 8, kind="endnote", structure={"region": "notes"}),
              block("1. Commentary for the first chapter.", 8, 1, "endnote", structure={"region": "notes"}),
              block("Chapter 2", 9, kind="endnote", structure={"region": "notes"}),
              block("1. Commentary for the second chapter.", 9, 1, "endnote", structure={"region": "notes"})]
    index = citations(blocks)
    entries = {e.entry_id: e for e in index.bibliography_entries}
    assert len(entries) == 2
    assert len(index.citation_matches) == 2
    assert {entries[m.bibliography_entry_id].normalized_keys["scope"] for m in index.citation_matches} == {"chapter:1", "chapter:2"}


def test_ocr_marker_keeps_raw_digit_span_and_rejects_quantity():
    provenance = ExtractionProvenance("ocr", "1", "ocr", "ocr_layer")
    blocks = [block("The archive recorded the sale.4 Later it recorded a cost of 4.5 units.", 1, provenance=provenance),
              block("4. A commentary about the sale.", 2, kind="endnote", structure={"region": "notes"})]
    index = citations(blocks)
    assert [c.raw_text for c in index.in_text_citations] == ["4"]
    assert len(index.citation_matches) == 1


def test_abbreviated_note_page_range_and_decimal_markers():
    provenance = ExtractionProvenance("ocr", "1", "ocr", "ocr_layer")
    blocks = [block("The stated result follows.45 Other measurements differed.", 0,
                    provenance=provenance, structure={"printed_page_label": "139"}),
              block("TABLE 10.2\nValues 3.0", 0, 1, provenance=provenance),
              block("Notes to Pages 131–46", 1, kind="header"),
              block("45. Commentary on the stated result.", 1, 1, "endnote", structure={"region": "notes"})]
    index = citations(blocks)
    assert [c.raw_text for c in index.in_text_citations] == ["45"]
    assert index.bibliography_entries[0].normalized_keys["page_end"] == "146"
    assert len(index.citation_matches) == 1


@pytest.mark.parametrize("style", ["footnote", "numeric", "bracket", "author_year"])
def test_generated_pdfs_run_real_parser_and_match_targets(tmp_path, style):
    path = tmp_path / (style + ".pdf")
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((50, 100), "The measurements support the stated result.", fontsize=12)
        if style in {"footnote", "numeric"}:
            page.insert_text((290, 94), "1", fontsize=7)
        else:
            page.insert_text((50, 130), "The prior study [1] reported this." if style == "bracket" else "Example (2020) reported this.")
        if style == "footnote":
            page.insert_text((50, 760), "1. This note describes the conditions of the measurement.", fontsize=9)
        else:
            page = doc.new_page()
            page.insert_text((50, 60), "References", fontsize=18)
            page.insert_text((50, 100), "1. Example, A. A research study. Journal 2 (2020)." if style != "author_year" else "Example, A. (2020). A research study. Journal 2.")
        doc.save(path)
    index = citations(prepare(PDFLayoutParser().parse(str(path), "doc")))
    assert index.in_text_citations
    assert index.citation_matches
    assert index.reference_style["style"] == {"footnote": "notes", "numeric": "numeric_citations", "bracket": "numeric_citations", "author_year": "author_year"}[style]


def test_note_cites_multiple_works_and_ibid_does_not_guess_after_multiple_sources():
    from core.models.extraction_models import BibliographyEntry, SourceLocation
    from core.services.extraction.note_bibliography_links import link_note_targets
    entries = [BibliographyEntry(str(i), 'doc', text, first_author_surname=name, year=year)
               for i, (name, year, text) in enumerate([
                   ('Vidal', '2001', 'Vidal, R. 2001. Records of the city.'),
                   ('Okoye', '2004', 'Okoye, A. 2004. Communities and trade.')])]
    notes = [BibliographyEntry('n'+str(i), 'doc', text, location=SourceLocation('doc', page_num=i),
                               normalized_keys={'scope': 'chapter:1'})
             for i, text in enumerate(['1. Vidal 2001; Okoye 2004: 12.', '2. Ibid., 44.'])]
    assert link_note_targets(notes, entries) == {'n0': ['0', '1']}


def test_genre_cues_require_document_evidence_and_prose():
    from core.services.extraction.structure.genre import annotate_genre
    from core.services.intelligence.argument_role_policy import heuristic_result
    blocks = [block('The archival manuscript describes colonial institutions and historical change. '+
                    'The records describe economic practices across many regions during this period. ', 0,
                    structure={'region': 'body'})]
    annotate_genre(blocks)
    context = {'block_type': 'paragraph', 'structure': blocks[0].structure}
    assert context['structure']['genre'] == 'humanities'
    assert heuristic_result('The archival record reflects a lasting change in land ownership.', context)['label'] == 'claim'
    context['structure']['region'] = 'notes'
    assert heuristic_result('The archival record reflects a lasting change in land ownership.', context)['argument_eligible'] is False
