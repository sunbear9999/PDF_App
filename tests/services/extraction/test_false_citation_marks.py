"""Powers, figure numbers, page numbers and affiliations are not citations; real marks beside them stay."""
from core.models.extraction_models import DocumentBlock
from core.services.extraction import page_furniture
from core.services.extraction.bibliography_extraction_service import BibliographyExtractionService
from core.services.extraction.block_roles import is_furniture
from core.services.extraction.citation_extraction_service import CitationExtractionService
from core.services.extraction.citation_matcher import CitationMatcher
from core.services.extraction.in_text_citation_extractor import InTextCitationExtractor


def block(text, page=1, number=0, kind="paragraph", bbox=None, size=9.0):
    return DocumentBlock(block_id=f"d_p{page}_b{number}", doc_id="d", page_num=page, block_type=kind,
                         exact_text=text, normalized_text=text, bbox=bbox or [40, 100, 500, 200], font_size=size)


def marks(text):
    title = block("A title page", page=0, number=9)
    return [c.raw_text for c in InTextCitationExtractor().extract([title, block(text)], "d")]


REFERENCES = "\n".join(f"{n}. Author{n}, A. Study number {n} of trees. Nature {n}, 1 (2001)." for n in range(1, 91))


def index(*blocks):
    service = CitationExtractionService(BibliographyExtractionService(), CitationMatcher())
    return service.build_citation_index("d", [*blocks, block(REFERENCES, page=9, kind="bibliography")])


def linked(result):
    done = {m.in_text_citation_id for m in result.citation_matches}
    return {c.raw_text: c.citation_id in done for c in result.in_text_citations}


def test_a_power_is_not_a_citation_but_the_software_reference_is():
    assert marks("albedo differences (R² < 0.1). The R² was lower and x³ grew from z⁰.") == []
    assert marks("a decent fit (R²), done in R⁸⁴.") == ["⁸⁴"]


def test_a_negative_power_of_a_unit_is_not_a_citation():
    assert marks("a flux of 50 W m−² and 3 kg m⁻³, as measured¹².") == ["¹²"]


def test_figure_and_table_numbers_are_not_citations():
    assert marks("Fig. ³ Temperature differences. A new region (Fig. ³b).") == []
    assert marks("See Figs. 2 and ³ here, Eq. ⁴ and pp. ¹².") == []
    assert marks("as Fig. 3a and earlier work¹² show") == ["¹²"]


def test_a_range_of_superscripts_names_every_reference_in_it():
    found = InTextCitationExtractor().extract([block("title", page=0), block("gradients of urbanization¹⁴–¹⁶.")], "d")
    assert [c.numeric_keys for c in found] == [["14", "15", "16"]]


def test_a_small_number_between_spaces_is_not_a_reference_beyond_the_list():
    result = index(block("t", page=0), block("the analysis included ²⁹³ cities, as before ¹² and elsewhere⁹⁵."))
    assert linked(result) == {"¹²": True, "⁹⁵": False}


def journal_page(page):
    footer = (f"{'²³⁴⁵⁶'[page - 1]}\nNATURE COMMUNICATIONS |  (2021) 12:6763 | "
              "https://doi.org/10.1038/s41467-021-26768-w | www.nature.com/naturecommunications")
    return [block("Trees cool the city¹ and its streets². " + "More text about trees. " * 8, page, 0),
            block(footer, page, 1, "footnote", [44, 751, 495, 759], 6.0)]


def test_a_long_journal_footer_is_furniture_and_its_page_number_neither_note_nor_citation():
    blocks = [b for page in range(1, 6) for b in journal_page(page)]
    page_furniture.detect(blocks)
    assert all(is_furniture(b) for b in blocks[1::2])
    result = index(block("t", page=0), *blocks)
    assert not [e for e in result.bibliography_entries if e.citation_style == "footnote"]
    assert linked(result) == {"¹": True, "²": True}


def test_a_download_stamp_is_furniture_however_long():
    stamp = ("19448007, 2024, 13, Downloaded from https://agupubs.onlinelibrary.wiley.com/doi/10.1029/2024GL109634 by "
             "A Library, Wiley Online Library on [09/08/2024]. See the Terms and Conditions "
             "(https://onlinelibrary.wiley.com/terms-and-conditions) on Wiley Online Library for rules of use; OA articles "
             "are governed by the applicable Creative Commons License")
    one = block("Last reference (2015).\n" + stamp)
    page_furniture.detect([one])
    assert [span[2] for span in one.furniture_spans] == ["download_stamp"]


def test_affiliations_behind_a_cover_sheet_are_not_notes():
    cover = block("ETH Library", page=0, kind="boilerplate")
    authors = block("Lorenzo Example¹", page=1, number=1, kind="heading")
    text = block("Heat harms people¹. " + "More text about heat. " * 9, page=1, number=2)
    lab = block("¹ Institute for Atmospheric and Climate Science, ETH Zurich, Zurich, Switzerland.",
                page=1, number=3, kind="footnote", bbox=[44, 718, 552, 739], size=6.0)
    result = index(cover, authors, text, lab)
    assert not [e for e in result.bibliography_entries if e.citation_style == "footnote"]
    assert linked(result) == {"¹": True} and len(result.in_text_citations) == 1


def test_a_paper_that_cites_by_author_and_year_has_no_numbered_marks():
    names = ["Adams", "Brown", "Clark", "Dean", "East", "Ford"]
    references = "\n".join(f"{n}, A. (200{i}). A study of roofs by {n}. City Press." for i, n in enumerate(names))
    body = block("Scenario PV¹⁰⁰ cools more. " + " ".join(f"Heat matters ({n}, 200{i})." for i, n in enumerate(names)))
    service = CitationExtractionService(BibliographyExtractionService(), CitationMatcher())
    result = service.build_citation_index("d", [block("t", page=0), body, block(references, page=9, kind="bibliography")])
    assert {c.citation_type for c in result.in_text_citations} == {"author_year"} and len(result.in_text_citations) == 6
