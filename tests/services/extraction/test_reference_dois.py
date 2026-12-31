"""A reference gets the right DOI or none: hyphens, line ends, links and the paper's own address."""
import fitz
import pytest

from core.models.extraction_models import DocumentBlock
from core.services.extraction.bibliography_extraction_service import BibliographyExtractionService
from core.services.extraction.citation_extraction_service import CitationExtractionService
from core.services.extraction.citation_matcher import CitationMatcher
from core.services.extraction.reference_doi import BOTH, LINK, TEXT, PdfDois, read_pdf_dois, text_doi


def block(text, number=0, page=3, kind="bibliography", **extra):
    lines = text.split("\n")
    rects = [[50, 100 + 12 * i, 400, 110 + 12 * i] for i in range(len(lines))]
    return DocumentBlock(block_id=f"d_p{page}_b{number}", doc_id="d", page_num=page, block_type=kind,
                         exact_text=text, normalized_text=text, structure={"line_rects": rects}, **extra)


def entries(blocks, pdf=None):
    service = CitationExtractionService(BibliographyExtractionService(), CitationMatcher())
    return [e for e in service.build_citation_index("d", blocks, pdf_dois=pdf).bibliography_entries
            if e.citation_style != "footnote"]


@pytest.mark.parametrize("raw, expected", [
    ("https://doi.org/10.1186/s12940‐016‐0103‐6", "10.1186/s12940-016-0103-6"),          # U+2010
    ("https://doi.org/10.1088/1748‐\n9326/ab6a23", "10.1088/1748-9326/ab6a23"),
    ("https://doi.\norg/10.1016/j.envres.2018.06.030 PMID: 29982151", "10.1016/j.envres.2018.06.030"),
    ("https://doi.org/10.\n3390/ijerph15030445 PMID: 29510520", "10.3390/ijerph15030445"),
    ("https://doi.org/10.1016/j.\njenvman.2018.08.017", "10.1016/j.jenvman.2018.08.017"),
    ("https://doi.org/10.1016/j.uclim.2020.\n100590", "10.1016/j.uclim.2020.100590"),
    ("https://doi.org/10.1016/s2542‐5196(23)\n00023‐2", "10.1016/s2542-5196(23)00023-2"),
    ("https://doi.org/10.5281/zenodo.\n⁸³³³³⁶²", "10.5281/zenodo.8333362"),
    ("https://doi.org/10.5067/MODIS/\nMYD16A2.006 (2017).", "10.5067/modis/myd16a2.006"),
    ("https://doi.org/10.1680/icembgi.65420.003.", "10.1680/icembgi.65420.003"),
    ("https://doi.org/10.1002/wea.3628\nMet Office. (2021).", "10.1002/wea.3628"),
    ("https://doi.org/10.1038/abc123\nAccessed 4 May 2020", "10.1038/abc123"),
    ("https://doi.org/10.1016/j.x.\n2019", ""),                    # a year or the rest of the DOI: unknown
    ("https://doi.org/10.1088/1748-", ""),                          # cut, and nothing follows
    ("Vol. 210.1234/abc", ""),
])
def test_a_printed_doi_is_repaired_or_left_out(raw, expected):
    assert text_doi("Smith, J. (2020). A title. " + raw)[0] == expected


LIST = ("1. Smith, J. Trees and heat. Nature 1, 2 (2001).\n2. Jones, K. Shade in streets. Cities 3, 4 (2002).\n"
        "3. Brown, L. Cool roofs. https://doi.org/10.1016/j.x.\n2019 (2003).")


def test_a_link_counts_only_for_the_reference_it_lies_on():
    pdf = PdfDois(links={3: [((200, 105), "10.1000/trees"), ((200, 141), "10.1016/j.x.2019")]})
    first, second, third = entries([block(LIST)], pdf)
    assert (first.doi, first.normalized_keys["doi_source"], first.url) == \
        ("10.1000/trees", LINK, "https://doi.org/10.1000/trees")
    assert second.doi is None and second.url is None
    assert (third.doi, third.normalized_keys["doi_source"]) == ("10.1016/j.x.2019", BOTH)


def test_two_different_links_on_one_reference_or_a_link_that_disagrees_with_the_text_are_not_used():
    pdf = PdfDois(links={3: [((200, 105), "10.1000/one"), ((300, 105), "10.1000/two")]})
    assert entries([block(LIST)], pdf)[0].doi is None
    text = LIST.replace("(2001).", "https://doi.org/10.1000/printed")
    first = entries([block(text)], PdfDois(links={3: [((200, 105), "10.1000/other")]}))[0]
    assert (first.doi, first.normalized_keys["doi_source"]) == ("10.1000/printed", TEXT)


def test_a_reference_never_gets_the_papers_own_doi():
    own = LIST.replace("(2002).", "https://doi.org/10.1038/own-paper")
    pdf = PdfDois(own=["10.1038/own-paper"], links={3: [((200, 105), "10.1038/own-paper")]})
    assert [e.doi for e in entries([block(own)], pdf)][:2] == [None, None]
    title = block("Our paper https://doi.org/10.1038/own-paper", 1, page=0, kind="paragraph")
    assert entries([title, block(own)])[1].doi is None               # read from the title page instead


def test_the_list_stops_at_the_acknowledgements():
    after = "\nAcknowledgements\nWe thank the city.\nAdditional information\nhttps://doi.org/10.1038/own-paper."
    found = entries([block(LIST.replace("https://doi.org/10.1016/j.x.\n2019 ", "") + after)])
    assert [e.reference_number for e in found] == ["1", "2", "3"]
    assert found[-1].raw_text.endswith("(2003).") and found[-1].doi is None


def test_the_list_goes_on_beside_a_margin_column():
    text = ("Adams, B. (2001). One study of trees. City Press.\nAcknowledgments\nCH is supported by a grant\n"
            "Clark, D. (2003). Another study of roofs. City Press.")
    assert [e.first_author_surname for e in entries([block(text)])] == ["Adams", "Clark"]


def test_a_page_range_and_an_issue_number_at_a_line_start_are_not_new_references():
    text = ("1.\nAda A. First study. J For. 2018; 116(2):164–\n77.\n2.\nBell B. Second study of it. Ambio. 2020; 5\n"
            "(1):247–66.\n3.\nCole C. Third study of it. Ambio. 2020; 6:1.\n4.\nDean D. Fourth study. Ambio. 2020; 7:1.\n"
            "5.\nEast E. Fifth study. Ambio. 2020; 8:1.")
    found = entries([block(text)])
    assert [e.reference_number for e in found] == ["1", "2", "3", "4", "5"]
    assert found[1].raw_text.endswith("(1):247–66.")


def test_links_are_read_from_the_file(tmp_path):
    path = str(tmp_path / "paper.pdf")
    with fitz.open() as doc:
        page = doc.new_page()
        for uri in ("https://doi.org/10.1000/ABC", "https://example.org/x", "https://dx.doi.org/10.1000%2Fdef"):
            page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(50, 100, 150, 110), "uri": uri})
        doc.set_metadata({"subject": "Journal, doi:10.1000/own"})
        doc.save(path)
    found = read_pdf_dois(path)
    assert found.own == ["10.1000/own"]
    assert found.links == {0: [((100, 105), "10.1000/abc"), ((100, 105), "10.1000/def")]}
    (tmp_path / "broken.pdf").write_bytes(b"not a pdf")
    assert read_pdf_dois(str(tmp_path / "broken.pdf")) == PdfDois()
