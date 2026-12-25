"""Identical structural rules on actual reflowable parsers, without a PDF layout."""
import pytest

from core.registries.pattern_detector_registry import PatternDetectorRegistry
from core.services.extraction.source_normalization import prepare_blocks, SourceNormalizationService
from core.services.extraction.semantic_block_service import SemanticBlockService
from core.services.extraction.section_structure_extractor import SectionStructureExtractor
from core.services.extraction.citation_extraction_service import CitationExtractionService
from core.services.extraction.citation_matcher import CitationMatcher
from core.services.extraction.bibliography_extraction_service import BibliographyExtractionService


@pytest.mark.parametrize("suffix", ["txt", "html", "docx", "epub"])
@pytest.mark.parametrize("formatted", [False, True])
def test_notes_references_and_exact_markers_across_formats(tmp_path, suffix, formatted):
    paragraphs = ["Chapter 1", "The archive describes a change.¹", "Notes", "Chapter 1",
                  "1. Example 2020 describes the surviving record.", "References",
                  "Example, A. (2020). Records of change. Journal 2."]
    path = tmp_path / ("source."+suffix)
    markup = "<html><body>"+"".join(f"<p>{p}</p>" for p in paragraphs)+"</body></html>"
    if formatted:
        markup = markup.replace("¹", "<sup><a href='#note1'>1</a></sup>")
    if suffix == "txt":
        from core.services.extraction.formats.plaintext_parser import PlainTextParser
        parser = PlainTextParser()
        path.write_text("\n\n".join(paragraphs))
    elif suffix == "html":
        from core.services.extraction.formats.html_parser import HtmlParser
        parser = HtmlParser()
        path.write_text(markup)
    elif suffix == "docx":
        docx = pytest.importorskip("docx")
        from core.services.extraction.formats.docx_parser import DocxParser
        parser = DocxParser()
        document = docx.Document()
        for paragraph in paragraphs:
            if formatted and "¹" in paragraph:
                p = document.add_paragraph(paragraph.replace("¹", ""))
                p.add_run("1").font.superscript = True
            else:
                document.add_paragraph(paragraph)
        document.save(path)
    else:
        epub = pytest.importorskip("ebooklib.epub")
        from core.services.extraction.formats.epub_parser import EpubParser
        parser = EpubParser()
        book = epub.EpubBook()
        book.set_identifier("fixture")
        book.set_title("Reference structure fixture")
        book.set_language("en")
        chapter = epub.EpubHtml(title="Chapter", file_name="chapter.xhtml", lang="en")
        chapter.content = markup
        book.add_item(chapter)
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        book.toc = [chapter]
        book.spine = [chapter]
        epub.write_epub(str(path), book)
    registry = PatternDetectorRegistry()
    registry.seed_builtin_packs()
    semantic = SemanticBlockService(registry)
    _, blocks = prepare_blocks(parser.parse(str(path), "fixture"), SourceNormalizationService(), semantic,
                               SectionStructureExtractor(semantic))
    index = CitationExtractionService(BibliographyExtractionService(), CitationMatcher()).build_citation_index("fixture", blocks)
    notes = [e for e in index.bibliography_entries if e.citation_style == "footnote"]
    assert len(notes) == 1
    expected = "1" if formatted and suffix != "txt" else "¹"
    marker = next(c for c in index.in_text_citations if c.raw_text == expected)
    block = next(b for b in blocks if b.block_id == marker.location.block_id)
    assert block.exact_text[marker.location.char_start:marker.location.char_end] == expected
    assert marker.reference_role == "notes"
    assert any(m.in_text_citation_id == marker.citation_id and m.bibliography_entry_id == notes[0].entry_id
               for m in index.citation_matches)
    assert notes[0].cited_entry_ids
    from tools.extraction_eval.pipeline_run import _citations
    observation = next(o for o in _citations(index, {b.block_id: b for b in blocks}) if o.kind == "note_marker")
    assert observation.attrs["number"] == 1
    assert observation.attrs["reference_role"] == "notes"
