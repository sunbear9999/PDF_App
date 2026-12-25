from core.models.extraction_models import BibliographyEntry, DocumentBlock
from core.registries.pattern_detector_registry import PatternDetectorRegistry
from core.services.extraction.cross_references import find
from core.services.extraction.structure.reference_style import note_targets


def _block(index, text, block_type="paragraph", page=1):
    block = DocumentBlock(f"d_p{page}_b{index}", "d", page, block_type, text, text)
    block.structure = {"region": "body"}
    return block


def _registry():
    registry = PatternDetectorRegistry()
    registry.seed_builtin_packs()
    return registry


def test_labels_resolve_to_their_unique_caption_or_heading_and_abstain_otherwise():
    blocks = [_block(0, "Kinship terms are listed in Table 8.1 (see also Chapter 3 and Appendix B)."),
              _block(1, "TABLE 8.1 Maya kinship terms", "caption"),
              _block(2, "Appendix B Wills", "heading"),
              _block(3, "Figure 2 appears twice", "caption"), _block(4, "Figure 2 again", "caption"),
              _block(5, "As Figure 2 shows, part of the data and section headings vary.")]
    refs = {(r.kind, r.label): r for r in find(blocks, registry=_registry())}
    assert refs[("table", "8.1")].target_block_id == "d_p1_b1"
    assert refs[("appendix", "B")].target_block_id == "d_p1_b2"
    assert refs[("chapter", "3")].reason == "no_target"
    assert refs[("figure", "2")].reason == "several_targets"
    assert not any(r.block.block_id in {"d_p1_b1", "d_p1_b2"} for r in refs.values())   # own labels skipped
    assert ("part", "OF") not in refs and ("section", "HEADINGS") not in refs


def test_note_references_use_the_note_scope():
    note = BibliographyEntry(entry_id="n12", doc_id="d", raw_text="12. A note.", citation_style="footnote",
                             reference_number="12")
    note.normalized_keys = {"scope": "endnotes:1", "scope_kind": "chapter"}
    blocks = [_block(0, "As argued above (supra note 12), and in n. 4 of another case.")]
    refs = {r.label: r for r in find(blocks, [note], _registry(), note_targets)}
    assert refs["12"].target_note_id == "n12" and refs["4"].reason == "no_target"


def test_spelled_out_chapter_headings_and_continued_tables():
    blocks = [_block(0, "As shown in Chapter 23 and Table 4.2, the cah persisted."),
              _block(1, "CHAPTER TWENTY-THREE", "heading"), _block(2, "TABLE 4.2 Naming patterns", "caption"),
              _block(3, "TABLE 4.2 (continued)", "caption")]
    refs = {(r.kind, r.label): r for r in find(blocks, registry=_registry())}
    assert refs[("chapter", "23")].target_block_id == "d_p1_b1"
    assert refs[("table", "4.2")].target_block_id == "d_p1_b2"


def test_back_matter_headings_and_parts_of_cited_works_are_not_targets():
    notes_heading = _block(2, "Chapter Ten", "heading")
    notes_heading.structure["region"] = "notes"
    blocks = [_block(0, "As we saw in Chapter 10 and Roys 1939: part 2, the cah endured."),
              _block(1, "CHAPTER TEN", "heading"), notes_heading, _block(3, "PART TWO", "heading")]
    refs = {(r.kind, r.label): r for r in find(blocks, registry=_registry())}
    assert refs[("chapter", "10")].target_block_id == "d_p1_b1"
    assert ("part", "2") not in refs
