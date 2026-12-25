"""The bibliography boundary decides how much of a document the citation
extractor treats as body text, so a false positive silently disables citation
extraction for the whole source.

The concrete failure: an arXiv preprint stamps "arXiv:2502.01679v1 [cs.CY]" down
page 1, the layout parser types that stamp as a heading, and the bibliography
*content* patterns (DOI/URL/arXiv) were matched against headings — so every
block from page 1 onward became "bibliography".
"""
from core.models.extraction_models import DocumentBlock
from core.registries.pattern_detector_registry import PatternDetectorRegistry
from core.services.extraction.section_structure_extractor import (
    SectionStructureExtractor,
)
from core.services.extraction.semantic_block_service import (
    BIBLIOGRAPHY_HEADING_TYPE,
    SemanticBlockService,
)


def _block(text, index, block_type="paragraph"):
    return DocumentBlock(
        block_id=f"b{index}",
        doc_id="doc",
        page_num=index // 4,
        block_type=block_type,
        exact_text=text,
        normalized_text=text.casefold(),
    )


def _paper_blocks():
    """An arXiv preprint: stamp on page 1, body, then a real reference list."""
    blocks = [
        _block("LIBRA: Measuring Bias of Large Language Models", 0, "heading"),
        _block("Abstract. Large language models have become common.", 1),
        _block("1 Introduction", 2, "heading"),
        _block("Prior work [1] explored local bias in depth and detail.", 3),
        _block("arXiv:2502.01679v1  [cs.CY]  2 Feb 2025", 4, "heading"),
        _block("We evaluate on a New Zealand corpus of 3000 prompts [2].", 5),
        _block("2 Related Work", 6, "heading"),
        _block("Earlier studies measured bias with template prompts [1,2].", 7),
        _block("References", 8, "heading"),
        _block("1. Alpha, A.: A study of bias. Journal 4, 1 (2001)", 9),
        _block("2. Beta, B.: Another study. https://doi.org/10.1/x (2002)", 10),
    ]
    return blocks


def _registry():
    registry = PatternDetectorRegistry()
    registry.seed_builtin_packs()
    return registry


def _extract(blocks):
    svc = SemanticBlockService(_registry())
    extractor = SectionStructureExtractor(svc)
    _, blocks = extractor.extract(svc.classify_blocks(blocks))
    return blocks


def test_arxiv_stamp_does_not_start_the_bibliography():
    blocks = _extract(_paper_blocks())
    types = [b.block_type for b in blocks]
    assert types[4] != "bibliography"        # the arXiv stamp itself
    assert types[5] == "paragraph"           # body text after it survives
    assert types[7] == "paragraph"


def test_real_reference_heading_still_starts_the_bibliography():
    blocks = _extract(_paper_blocks())
    assert [b.block_type for b in blocks[8:]] == ["bibliography"] * 3


def test_heading_lookup_uses_the_heading_pattern_type_only():
    """Content packs share the "bibliography" type; headings have their own."""
    registry = _registry()
    heading_ids = {p.pack_id for p in registry.get_packs_for_type(BIBLIOGRAPHY_HEADING_TYPE)}
    content_ids = {p.pack_id for p in registry.get_packs_for_type("bibliography")}
    assert "bibliography_headings" in heading_ids
    assert "doi_url" in content_ids
    assert "doi_url" not in heading_ids


def test_reference_heading_without_a_reference_list_is_rejected():
    """A "Notes" section of prose must not swallow the rest of the document."""
    blocks = _extract([
        _block("1 Introduction", 0, "heading"),
        _block("The argument proceeds in three steps.", 1),
        _block("Notes", 2, "heading"),
        _block("We thank the reviewers for their careful reading.", 3),
        _block("The authors declare no competing interests.", 4),
        _block("Correspondence should be addressed to the first author.", 5),
    ])
    assert all(b.block_type != "bibliography" for b in blocks)


def test_a_wrongly_marked_block_is_restored():
    """This pass owns the boundary in both directions."""
    blocks = _paper_blocks()
    blocks[5].block_type = "bibliography"    # as BlockClassifier would leave it
    assert _extract(blocks)[5].block_type == "paragraph"
