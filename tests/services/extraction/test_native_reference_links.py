"""Real PDF link geometry must inform canonical notes/reference matching."""
import fitz
import pytest

from core.registries.pattern_detector_registry import PatternDetectorRegistry
from core.services.extraction.pdf_layout_parser import PDFLayoutParser, block_char_rects, parse_block_id
from core.services.extraction.source_normalization import prepare_blocks, SourceNormalizationService
from core.services.extraction.semantic_block_service import SemanticBlockService
from core.services.extraction.section_structure_extractor import SectionStructureExtractor
from core.services.extraction.citation_extraction_service import CitationExtractionService
from core.services.extraction.bibliography_extraction_service import BibliographyExtractionService
from core.services.extraction.citation_matcher import CitationMatcher


@pytest.mark.parametrize("destination", ["note", "reference", "page_top"])
def test_native_destination_distinguishes_identical_numbers(tmp_path, destination):
    path = tmp_path / "linked.pdf"
    with fitz.open() as pdf:
        pdf.new_page().insert_text((72, 100), "The archive describes the observed change.1")
        pdf.new_page().insert_text((72, 72), "Notes", fontsize=16)
        pdf[1].insert_text((72, 110), "1. A prose note explaining the surviving historical record.")
        pdf.new_page().insert_text((72, 72), "References", fontsize=16)
        pdf[2].insert_text((72, 110), "1. Example, A. (2020). Records and observations. Journal 2.")
        pdf[2].insert_text((72, 135), "2. Author, B. (2021). Another observation. Journal 3.")
        target_page = 1 if destination == "note" else 2
        target_point = fitz.Point(72, 110) if destination != "page_top" else fitz.Point(0, 0)
        pdf[0].insert_link({"kind": fitz.LINK_GOTO, "from": pdf[0].search_for("1")[0],
                            "page": target_page, "to": target_point})
        pdf.save(path)
    registry = PatternDetectorRegistry()
    registry.seed_builtin_packs()
    semantic = SemanticBlockService(registry)
    _, blocks = prepare_blocks(PDFLayoutParser().parse(str(path), "doc"), SourceNormalizationService(),
                               semantic, SectionStructureExtractor(semantic))
    service = CitationExtractionService(BibliographyExtractionService(), CitationMatcher())
    index = service.build_citation_index("doc", blocks)
    marker = next(c for c in index.in_text_citations if c.citation_type == "native_numeric")
    source = next(b for b in blocks if b.block_id == marker.location.block_id)
    start, end = marker.location.char_start, marker.location.char_end
    assert source.exact_text[start:end] == "1"
    with fitz.open(path) as pdf:
        recovered, rects = block_char_rects(pdf[0], parse_block_id(source.block_id)[1], start, end)
    assert recovered == source.exact_text and len(rects) == 1
    matches = [m for m in index.citation_matches if m.in_text_citation_id == marker.citation_id]
    if destination == "page_top":
        assert matches == [] and marker.reference_role == "unresolved"
    else:
        assert len(matches) == 1
        target = next(e for e in index.bibliography_entries if e.entry_id == matches[0].bibliography_entry_id)
        assert target.location.page_num == target_page
        assert marker.reference_role == ("notes" if destination == "note" else "numeric_citations")
        assert matches[0].score_breakdown == {"native_destination": 1.0}


def test_native_destination_does_not_choose_between_overlapping_entries():
    from types import SimpleNamespace
    from core.services.extraction.native_reference_links import native_targets
    citation = SimpleNamespace(location=SimpleNamespace(char_start=10, char_end=11))
    block = SimpleNamespace(structure={"native_links": [
        {"char_start": 10, "char_end": 11, "target_page": 1, "target_point": [72, 110]}]})
    index = {1: [(SimpleNamespace(entry_id="a"), [70, 100, 300, 115]),
                 (SimpleNamespace(entry_id="b"), [70, 100, 300, 115])]}
    assert native_targets(citation, block, index) == []
