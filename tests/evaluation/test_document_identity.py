"""A paper from a university repository: the cover sheet's own DOI and download date are not the paper's."""
import fitz

from core.evaluation import document_identity as identity

COVER = ("Repository Collection\nTrees in cities\nJournal Article\nPublication date: 2021-11-23\n"
         "Permanent link: https://doi.org/10.3929/repository-b-000517848\n"
         "Originally published in: Nature Communications 12, https://doi.org/10.1038/s41467-021-26768-w\n")


def paper(*pages, **metadata):
    doc = fitz.open()
    for text in pages:
        doc.new_page().insert_text((40, 60), text, fontsize=8)
    doc.set_metadata({"creationDate": "D:20260904120000Z", **metadata})
    return doc


def test_the_published_doi_beats_the_repositorys():
    with paper(COVER, "Trees in cities\nReceived: 5 March 2020") as doc:
        assert identity.own_dois(doc) == ["10.1038/s41467-021-26768-w"]
        assert identity.document_doi(doc) == "10.1038/s41467-021-26768-w"
        assert identity.publication_year(doc) == "2021"


def test_without_a_statement_the_first_printed_doi_and_the_file_date_are_used():
    with paper("A plain paper\nhttps://doi.org/10.1000/plain") as doc:
        assert identity.own_dois(doc) == []
        assert (identity.document_doi(doc), identity.publication_year(doc)) == ("10.1000/plain", "2026")


def test_the_exact_licence_wins_over_a_general_mention():
    with paper("Open access under a Creative Commons licence", "Licensed under CC BY 4.0 by the authors") as doc:
        assert identity.licence_statement(doc) == {"page": 2, "text": "CC BY 4.0"}
