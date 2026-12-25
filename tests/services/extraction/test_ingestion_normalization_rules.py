"""Format-independent ingestion rules: notes ↔ bibliography, hanging indents,
overprinted PDF lines, EPUB markup text and document-level entity consistency."""
from bs4 import BeautifulSoup

from core.models.extraction_models import BibliographyEntry, DocumentBlock
from core.models.intelligence_models import EntityMention
from core.services.extraction.bibliography_extraction_service import BibliographyExtractionService
from core.services.extraction.formats._markup_text import element_text, is_publisher_furniture
from core.services.extraction.note_bibliography_links import link_notes, link_note_targets
from core.services.extraction.pdf_layout_parser import _visible_lines
from core.services.intelligence.entity_document_consistency import (
    glued_words, place_evidence, spelling_variants, type_consensus,
)
from core.services.intelligence.entity_refinement import _ORG_WORDS


def _entry(entry_id, text, style="author_title", number=None):
    return BibliographyEntry(entry_id=entry_id, doc_id="d", raw_text=text, citation_style=style,
                             reference_number=number)


def test_notes_link_to_bibliography_by_author_and_title_words():
    entries = [_entry("anatomy", "Paxton, Robert O. The Anatomy of Fascism. New York: Vintage, 2004."),
               _entry("stages", "Paxton, Robert O. “The Five Stages of Fascism.” The Journal of Modern History 70."),
               _entry("payne", "Payne, Stanley G. Fascism Comparison and Definition. Madison, 1980.")]
    notes = [_entry("n1", "¹ Stanley G. Payne, Fascism Comparison and Definition (Madison, 1980), 5.", "footnote", "1"),
             _entry("n2", "² Paxton, “Five Stages”, 6", "footnote", "2"),
             _entry("n3", "³ Ibid.", "footnote", "3"),
             _entry("n4", "⁴ Paxton, 12", "footnote", "4")]
    links = link_notes(notes, entries)
    assert links == {"n1": "payne", "n2": "stages", "n3": "stages"}   # "Paxton, 12" is ambiguous


def test_note_links_allow_coauthors_possessives_and_layout_hyphens():
    service = BibliographyExtractionService()
    entries = [
        service.normalize_entry("Wall, Richard, Jean Robin, and Peter Laslett. 1983. Family Forms.", "d"),
        service.normalize_entry("Kurjack, Edward B. 1974. Maya Communities.", "d"),
        service.normalize_entry("Lockhart, James. 1992. The Nahuas After the Conquest.", "d"),
    ]
    notes = [
        _entry("n1", "1. Wall, Robin, and Laslett 1983; Kurjack’s (1974: 53).", "footnote", "1"),
        _entry("n2", "2. Lock-\nhart, 1992: 72.", "footnote", "2"),
    ]
    targets = link_note_targets(notes, entries)
    assert set(targets["n1"]) == {entries[0].entry_id, entries[1].entry_id}
    assert targets["n2"] == [entries[2].entry_id]


def test_ibid_note_keeps_previous_source_and_adds_explicit_source():
    service = BibliographyExtractionService()
    entries = [
        service.normalize_entry("Thompson, Philip C. 1978. Tekanto.", "d"),
        service.normalize_entry("Lockhart, James. 1992. The Nahuas.", "d"),
    ]
    notes = [
        _entry("n1", "1. Thompson 1978: 100.", "footnote", "1"),
        _entry("n2", "2. Ibid., 106; Lockhart, 1992: 72.", "footnote", "2"),
    ]
    targets = link_note_targets(notes, entries)
    assert targets["n2"] == [entries[0].entry_id, entries[1].entry_id]


def _bib_block(block_id, lines, x0s, page=3):
    text = "\n".join(lines)
    return DocumentBlock(block_id, "d", page, "bibliography", text, text.lower(),
                         bbox=[min(x0s), 0, 500, 100], line_x0=x0s)


def test_hanging_indent_starts_entries_that_open_without_an_author():
    block = _bib_block("b1", [
        "Cox, Lloyd. “Trumpism.” Distinktion, 2025, 1–18.", "https://doi.org/10.1080/x",
        "“Decree against Public Enemies.” United States Holocaust Memorial Museum. Accessed",
        "December 9, 2025. https://encyclopedia.ushmm.org/content/en/article/decree-against-",
        "public-enemies",
        "Donald J. Trump: “The Animal That Shot the Two National Guardsmen.” Trump’s Truth.",
        "Accessed December 9, 2025."], [72, 108, 72, 108, 108, 72, 108])
    entries = BibliographyExtractionService().segment_entries([block], "d")
    assert [e.raw_text.split()[0] for e in entries] == ["Cox,", "“Decree", "Donald"]


def test_overprinted_pdf_lines_are_read_once():
    line = {"bbox": (72, 99, 438, 117), "spans": [{"text": "Scholarly Horizons", "size": 12}]}
    twin = {"bbox": (72.4, 99.2, 438, 117), "spans": [{"text": "Scholarly Horizons", "size": 12}]}
    following = {"bbox": (72, 123, 239, 141), "spans": [{"text": "Undergraduate Journal", "size": 12}]}
    kept = [index for index, _line in _visible_lines({"lines": [line, twin, following]})]
    assert kept == [0, 2]


def test_epub_markup_joins_inline_elements_and_marks_page_breaks():
    html = ('<body><header class="pg-boilerplate"><p>Release date: 2021</p></header>'
            '<p><span class="init">T</span>he people were taught to <span class="pageNum">[<a>viii</a>]</span> '
            'read. <span class="sc">Geo. H. Barton</span>, Director</p></body>')
    soup = BeautifulSoup(html, "html.parser")
    header, body = soup.find_all("p")
    text, spans = element_text(body)
    assert text.startswith("The people were taught to [viii] read.")
    assert text.endswith("Geo. H. Barton, Director")
    assert [text[a:b] for a, b, _label in spans] == ["[viii]"]
    assert is_publisher_furniture(header) and not is_publisher_furniture(body)


def _m(surface, etype, sid="s", start=0, **meta):
    return EntityMention(surface_text=surface, entity_type=etype, sentence_id=sid, char_start=start,
                         char_end=start + len(surface), metadata=dict(meta))


def test_type_consensus_keeps_rule_evidence():
    mentions = [_m("Madge", "PERSON") for _ in range(4)] + [_m("Madge", "PRODUCT"),
                                                           _m("Madge", "ORG", type_evidence=True)]
    type_consensus(mentions)
    assert [m.entity_type for m in mentions] == ["PERSON"] * 5 + ["ORG"]


def test_places_by_locative_use_and_by_stem():
    texts = {f"s{i}": f"They sailed to Waikiki at dawn {i}." for i in range(3)}
    texts["v"] = "Nuuanu Valley was green; Nuuanu was quiet."
    mentions = [_m("Waikiki", "ORG", f"s{i}", 15) for i in range(3)]
    mentions += [_m("Nuuanu Valley", "LOCATION", "v", 0), _m("Nuuanu", "PERSON", "v", 25)]
    place_evidence(mentions, texts, _ORG_WORDS)
    assert {m.surface_text: m.entity_type for m in mentions} == {
        "Waikiki": "LOCATION", "Nuuanu Valley": "LOCATION", "Nuuanu": "LOCATION"}


def test_vocabulary_rules_for_noisy_text():
    vocabulary = {"if", "he", "you", "challoner", "john"}
    known = lambda word: word.casefold() in vocabulary   # noqa: E731
    assert glued_words("Ifhe", known) and not glued_words("Feldwisch", known)
    people = [_m("Challoner", "PERSON") for _ in range(3)] + [_m("Challonor", "PERSON")]
    assert spelling_variants(people, known) == {"Challonor": "Challoner"}
