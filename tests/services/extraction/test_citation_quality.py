"""Regression tests for the citation extraction defects fixed alongside the
notes-dock crash: acronym glosses read as citations, footnote marks matched to
arbitrary references, grouped citations crediting one entry, per-entry
bibliography pages, and legal sources producing no citation index at all.
"""
import pytest

from core.models.extraction_models import DocumentBlock
from core.services.extraction.bibliography_extraction_service import (
    BibliographyExtractionService,
)
from core.services.extraction.citation_extraction_service import (
    CitationExtractionService,
    InTextCitationExtractor,
)
from core.services.extraction.citation_matcher import (
    CitationMatcher,
    authority_key,
)


def _block(text, page=0, block_id="b1", block_type="paragraph"):
    return DocumentBlock(
        block_id=block_id,
        doc_id="doc",
        page_num=page,
        block_type=block_type,
        exact_text=text,
        normalized_text=text.casefold(),
    )


def _service():
    return CitationExtractionService(BibliographyExtractionService(), CitationMatcher())


def test_reference_continuation_keeps_all_spans_and_excludes_masked_furniture():
    first = _block("1. Example, A. (2020). A report with a title", page=2, block_id="first", block_type="bibliography")
    second = _block("continued across the column.\nPAGE HEADER\nJournal 3, 10–20.\n2. Author, B. (2021). Another report.",
                    page=3, block_id="second", block_type="bibliography")
    start = second.exact_text.index("PAGE HEADER")
    second.furniture_spans = [[start, start+len("PAGE HEADER"), "running_head"]]
    entries = BibliographyExtractionService().segment_entries([first, second], "doc")
    assert len(entries) == 2
    entry = entries[0]
    assert "PAGE HEADER" not in entry.raw_text
    assert [span["block_id"] for span in entry.source_spans] == ["first", "second", "second"]
    source = {b.block_id: b for b in (first, second)}
    pieces = [source[s["block_id"]].exact_text[s["char_start"]:s["char_end"]] for s in entry.source_spans]
    assert "\n".join(pieces) == entry.raw_text
    assert entry.location.page_num == 2
    assert entry.location.char_end == len(first.exact_text)
    assert all("Another report" not in text for text in pieces)


# ── in-text detection ──────────────────────────────────────────────────────

def test_acronym_gloss_is_not_a_citation():
    """"(AI)" and "(IGRA)" are definitions, not author-year citations."""
    blocks = [_block("artificial intelligence (AI) and the Gaming Act (IGRA) apply.")]
    assert InTextCitationExtractor().extract(blocks, "doc") == []


def test_author_year_citation_still_detected():
    cits = InTextCitationExtractor().extract(
        [_block("as shown before (Smith et al., 2020).")], "doc"
    )
    assert [c.citation_type for c in cits] == ["author_year"]
    assert cits[0].year == "2020"


def test_footnote_marks_are_not_citations():
    """A bare "*" or "§" carries no reference key and used to match a random entry."""
    cits = InTextCitationExtractor().extract([_block("See note * and § later.")], "doc")
    assert all(c.citation_type != "footnote" for c in cits)


def test_superscript_exponent_is_not_a_reference():
    """PDF parsing gives exponents and reference markers the same Unicode form."""
    for text in ("about 10³ per unit", "per m² of floor", "445 gCO² emitted"):
        assert InTextCitationExtractor().extract([_block(text)], "doc") == [], text


def test_superscript_after_a_short_word_is_still_a_reference():
    cits = InTextCitationExtractor().extract([_block("this law¹ and that act²")], "doc")
    assert sorted(c.numeric_keys[0] for c in cits) == ["1", "2"]


def test_superscript_year_is_not_a_reference():
    cits = InTextCitationExtractor().extract([_block("published ²⁰²⁵ overall")], "doc")
    assert cits == []


def test_superscript_reference_marker_is_detected():
    cits = InTextCitationExtractor().extract([_block("shown by prior work¹,²")], "doc")
    assert len(cits) == 1
    assert cits[0].numeric_keys == ["1", "2"]


def test_identical_offsets_in_two_blocks_both_survive():
    """Span keys are per-block; keying them by page dropped the second one."""
    cits = InTextCitationExtractor().extract(
        [_block("see [4]", page=1, block_id="a"),
         _block("see [7]", page=1, block_id="b")],
        "doc",
    )
    assert sorted(c.numeric_keys[0] for c in cits) == ["4", "7"]


def test_rebuilding_unchanged_citation_index_keeps_occurrence_ids():
    blocks = [
        _block("The result follows Smith (2020).", block_id="body"),
        _block("Smith, J. (2020). The result. Journal of Tests.",
               page=2, block_id="reference", block_type="bibliography"),
    ]
    service = _service()
    first = service.build_citation_index("doc", blocks)
    second = service.build_citation_index("doc", blocks)
    assert [item.citation_id for item in first.in_text_citations] == [
        item.citation_id for item in second.in_text_citations
    ]
    assert [item.entry_id for item in first.bibliography_entries] == [
        item.entry_id for item in second.bibliography_entries
    ]
    assert [item.match_id for item in first.citation_matches] == [
        item.match_id for item in second.citation_matches
    ]


def test_legal_short_form_and_statute_are_detected():
    cits = InTextCitationExtractor().extract(
        [_block("citing 331 F.3d 1094, 1104 under 25 U.S.C. § 2710(d)(3).")], "doc"
    )
    assert {c.citation_type for c in cits} == {"legal", "statute"}


@pytest.mark.parametrize("text,key", [
    ("207 U. S. 564, 576 (1908)", "207|us|564"),
    ("123 F. Supp. 2d 1564 (S.D. Tex. 1999)", "123|fsupp2d|1564"),
    ("42 U. S. C. § 1983", "42|usc|1983"),
    ("25 C.F.R. § 1302.1", "25|cfr|1302.1"),
])
def test_spaced_reporters_and_code_citations_have_one_shared_authority_key(text, key):
    citations = InTextCitationExtractor().extract([_block(text)], "doc")
    assert len(citations) == 1
    assert authority_key(citations[0].raw_text) == key


def test_reporter_page_or_statute_section_is_not_recorded_as_a_year():
    citations = InTextCitationExtractor().extract(
        [_block("See 123 F. Supp. 2d 1564 and 42 U.S.C. § 1983.")], "doc")
    assert len(citations) == 2
    assert all(c.year is None for c in citations)


def test_different_decimal_regulation_sections_do_not_merge():
    assert authority_key("25 C.F.R. § 1302.1") != authority_key("25 C.F.R. § 1302.2")


def test_spaced_and_compact_case_citations_group_as_the_same_authority():
    index = _service().build_citation_index("doc", [
        _block("See 207 U. S. 564, 576 (1908)."),
        _block("Again 207 U.S. 564 controls.", block_id="b2"),
    ])
    assert len(index.bibliography_entries) == 1
    assert len(index.citation_matches) == 2


def test_legal_authorities_are_matched_even_when_an_academic_bibliography_exists():
    index = _service().build_citation_index("doc", [
        _block("In 2018 the rule changed under 207 U. S. 564 (1908)."),
        _block("Smith, J. (2018). Academic work. Journal of Tests.",
               page=2, block_id="reference", block_type="bibliography"),
    ])
    assert len(index.citation_matches) == 1
    entry = next(e for e in index.bibliography_entries
                 if e.entry_id == index.citation_matches[0].bibliography_entry_id)
    assert authority_key(entry.raw_text) == "207|us|564"


# ── bibliography parsing ───────────────────────────────────────────────────

def test_reference_marker_is_not_part_of_the_surname():
    entry = BibliographyExtractionService().normalize_entry(
        "1. IEA (2025). Energy and AI. Report.", "doc"
    )
    assert entry.reference_number == "1"
    assert entry.first_author_surname == "IEA"


def test_title_stops_at_the_end_of_its_clause():
    entry = BibliographyExtractionService().normalize_entry(
        "3. Siddik, M. (2021). The environmental footprint of data centers. "
        "Environ. Res. Lett. 16, 064017. https://doi.org/10.1088/x",
        "doc",
    )
    assert entry.title == "The environmental footprint of data centers"


def test_printed_page_number_before_ditto_is_not_a_reference_number():
    entries = BibliographyExtractionService().segment_entries([
        _block("Gruzinski, Serge. 1987. Earlier work.\n"
               "61. —. 1989. Later work.", block_id="bib", block_type="bibliography")
    ], "doc")
    assert len(entries) == 2
    assert entries[1].reference_number is None
    assert entries[1].first_author_surname == "Gruzinski"
    assert entries[1].year == "1989"


def test_each_entry_keeps_its_own_page():
    """Every entry used to inherit the first bibliography block's page."""
    entries = BibliographyExtractionService().segment_entries(
        [_block("[1] Alpha, A. (2001). First work. Journal.", page=8,
                block_id="p8", block_type="bibliography"),
         _block("[2] Beta, B. (2002). Second work. Journal.", page=9,
                block_id="p9", block_type="bibliography")],
        "doc",
    )
    assert [e.location.page_num for e in entries] == [8, 9]


# ── matching ───────────────────────────────────────────────────────────────

def _numbered_bibliography():
    return [
        _block("[1] Alpha, A. (2001). First work. Journal.", page=5,
               block_id="bib", block_type="bibliography"),
        _block("[2] Beta, B. (2002). Second work. Journal.", page=5,
               block_id="bib", block_type="bibliography"),
        _block("[3] Gamma, G. (2003). Third work. Journal.", page=5,
               block_id="bib", block_type="bibliography"),
    ]


def test_grouped_citation_credits_every_entry_it_names():
    index = _service().build_citation_index(
        "doc", [_block("prior work [1,3] shows")] + _numbered_bibliography()
    )
    matched = {
        next(e.reference_number for e in index.bibliography_entries
             if e.entry_id == m.bibliography_entry_id)
        for m in index.citation_matches
    }
    assert matched == {"1", "3"}


def test_unmatched_citation_is_not_attached_to_an_arbitrary_entry():
    index = _service().build_citation_index(
        "doc", [_block("prior work [99] shows")] + _numbered_bibliography()
    )
    assert index.citation_matches == []
    assert len(index.unmatched_in_text_ids) == 1


def test_exact_reference_number_is_never_marked_ambiguous():
    index = _service().build_citation_index(
        "doc", [_block("prior work [2] shows")] + _numbered_bibliography()
    )
    assert index.ambiguous_match_ids == []
    assert [m.confidence for m in index.citation_matches] == [1.0]


def test_short_surname_does_not_match_inside_a_longer_one():
    matcher = CitationMatcher()
    entries = BibliographyExtractionService().segment_entries(
        [_block("Li, Q. (1999). A study. Journal.\nZhao, R. (1998). Other. Journal.",
                block_id="bib", block_type="bibliography")],
        "doc",
    )
    citation = InTextCitationExtractor().extract(
        [_block("as reported (Williams, 1999)")], "doc"
    )[0]
    assert all(m.confidence == 0 for m in [matcher.match(citation, entries)])


# ── legal sources without a reference list ─────────────────────────────────

def test_authority_key_ignores_pin_cites_and_subsections():
    assert authority_key("331 F.3d 1094, 1104") == authority_key("331 F.3d 1094")
    assert authority_key("25 U.S.C. § 2710(d)(3)") == authority_key("25 U.S.C. § 2710")


def test_inline_authorities_become_entries_when_there_is_no_bibliography():
    index = _service().build_citation_index("doc", [
        _block("See 331 F.3d 1094, 1104; see also 25 U.S.C. § 2710.", page=2),
        _block("Again 331 F.3d 1094 controls.", page=3, block_id="b2"),
    ])
    assert len(index.bibliography_entries) == 2      # one case, one statute
    assert len(index.citation_matches) == 3          # three occurrences
    assert index.unmatched_in_text_ids == []


def test_year_line_inside_a_wrapped_entry_does_not_split_it():
    """Splitting at every line with a year cut arXiv ids into "00434" entries."""
    entries = BibliographyExtractionService().segment_entries(
        [_block(
            "Devlin, J.: BERT: pre-training of deep bidirectional transformers.\n"
            "arXiv:1810.\n04805 (2018)\n"
            "Radford, A.: Language models are unsupervised multitask learners.\n"
            "arXiv:1904.\n03771 (2019)",
            block_id="bib", block_type="bibliography",
        )],
        "doc",
    )
    assert len(entries) == 2
    assert all(e.first_author_surname in {"Devlin", "Radford"} for e in entries)


@pytest.mark.parametrize("text", [
    "Results follow (World Health Organization, 2020).",
    "Results follow (García & O’Neil, 2020a, pp. 3–4).",
    "World Health Organization (2020) reports the results.",
    "García and O’Neil (2020a) report the results.",
])
def test_institutional_unicode_and_narrative_author_year_forms(text):
    citations = InTextCitationExtractor().extract([_block(text)], "doc")
    assert len(citations) == 1
    assert citations[0].year.startswith("2020")
    location = citations[0].location
    assert text[location.char_start:location.char_end] == citations[0].raw_text


def test_same_author_year_suffixes_match_the_right_work():
    index = _service().build_citation_index("doc", [
        _block("The result follows (Smith, 2020b)."),
        _block("Smith, J. (2020a). First study. Journal.\nSmith, J. (2020b). Second study. Journal.",
               block_id="bib", block_type="bibliography"),
    ])
    assert len(index.citation_matches) == 1
    entry = next(entry for entry in index.bibliography_entries
                 if entry.entry_id == index.citation_matches[0].bibliography_entry_id)
    assert entry.year == "2020b"


def test_wrong_publication_year_does_not_match_on_surname_alone():
    index = _service().build_citation_index("doc", [
        _block("The result follows (Smith, 2020)."),
        _block("Smith, J. (2019). Different study. Journal.", block_id="bib", block_type="bibliography"),
    ])
    assert not index.citation_matches and len(index.unmatched_in_text_ids) == 1


def test_resolution_records_style_candidates_margin_and_state():
    index = _service().build_citation_index("doc", [
        _block("The result follows (Smith, 2020b)."),
        _block("Smith, J. (2020a). First study. Journal.\n"
               "Smith, J. (2020b). Second study. Journal.\n"
               "Jones, R. (2020b). Other study. Journal.",
               block_id="bib", block_type="bibliography"),
    ])
    decision = next(row for row in index.citation_resolutions
                    if row.citation_style == "author_year")
    target = next(entry for entry in index.bibliography_entries
                  if entry.entry_id == decision.target_entry_id)
    assert decision.state == "accepted"
    assert target.year == "2020b" and target.first_author_surname == "Smith"
    assert decision.margin > 0
    assert decision.score_breakdown["author_year_combined"] > 0


def test_resolution_abstains_when_style_has_no_compatible_candidate():
    index = _service().build_citation_index("doc", [
        _block("The result follows (Smith, 2020)."),
        _block("Smith, J. (2019). Different study. Journal.",
               block_id="bib", block_type="bibliography"),
    ])
    decision = next(row for row in index.citation_resolutions
                    if row.citation_style == "author_year")
    assert decision.state == "unmatched"
    assert decision.candidate_entry_ids == []
    assert decision.reason == "no candidates for citation style"


def test_grouped_years_and_authors_preserve_suffix_and_exact_spans():
    text = "Results (Smith, 2020a, 2020b; Jones, 2021, p. 4) were compared."
    citations = InTextCitationExtractor().extract([_block(text)], "doc")
    assert [citation.year for citation in citations] == ["2020a", "2020b", "2021"]
    assert all(text[c.location.char_start:c.location.char_end] == c.raw_text for c in citations)


@pytest.mark.parametrize("text", ["(CA5 2020)", "(E.D. Cal. 2004)", "(Jan. 2020)", "(Ord. 2004-09, 10-4-2004)"])
def test_legal_court_and_calendar_parentheses_are_not_academic_citations(text):
    assert not InTextCitationExtractor().extract([_block(text)], "doc")


def test_legal_short_reporter_and_id_chain_link_to_full_authority():
    index = _service().build_citation_index("doc", [
        _block("LaCoste, 821 F.3d 1187, 1192 (9th Cir. 2016).", block_id="full"),
        _block("LaCoste, 821 F.3d at 1192. Id. at 1193. See also id. at 1194.", block_id="short"),
    ])
    assert len(index.bibliography_entries) == 1
    assert len(index.in_text_citations) == len(index.citation_matches) == 4
    assert not index.unmatched_in_text_ids
    assert len({match.bibliography_entry_id for match in index.citation_matches}) == 1


def test_short_reporter_with_two_cases_in_one_volume_stays_unresolved():
    index = _service().build_citation_index("doc", [
        _block("See 821 F.3d 100 and 821 F.3d 110. Again 821 F.3d at 125."),
    ])
    short = next(c for c in index.in_text_citations if c.citation_type == "legal_short")
    assert short.resolution_method == "ambiguous_volume_reporter"
    assert short.citation_id in index.unmatched_in_text_ids


def test_id_does_not_cross_a_missing_or_multiple_reference():
    index = _service().build_citation_index("doc", [
        _block("See 821 F.3d 100. Other work [1,2]. Id. at 123."),
    ])
    short = next(c for c in index.in_text_citations if c.citation_type == "legal_short")
    assert not short.resolved_authority_key
    assert short.citation_id in index.unmatched_in_text_ids


def test_duplicate_numbered_references_are_flagged_as_ambiguous():
    index = _service().build_citation_index("doc", [
        _block("Other work [1]."),
        _block("[1] Smith, J. (2020). First study. Journal.", block_id="bib1", block_type="bibliography"),
        _block("[1] Jones, J. (2021). Second study. Journal.", block_id="bib2", block_type="bibliography"),
    ])
    assert index.ambiguous_match_ids


def test_partly_matched_group_reports_the_missing_key():
    index = _service().build_citation_index("doc", [_block("Findings [1,99] apply.")] + _numbered_bibliography())
    citation = index.in_text_citations[0]
    assert citation.unmatched_numeric_keys == ["99"]
    assert citation.citation_id in index.unmatched_in_text_ids
    assert len(index.citation_matches) == 1


def test_explicit_missing_number_cannot_match_a_doi_in_neighboring_context():
    index = _service().build_citation_index("doc", [
        _block("See [99]. Another source is at 10.1000/example."),
        _block("[1] Smith, J. (2020). Different research. doi:10.1000/example",
               block_id="bib", block_type="bibliography"),
    ])
    assert index.citation_matches == []


@pytest.mark.parametrize("marker", ["[1]", "(1)", "1.", "1)", "1"])
def test_shared_bibliography_parser_accepts_legacy_numbering_forms(marker):
    entry = BibliographyExtractionService().normalize_entry(f"{marker} Smith, J. (2020). Relevant study.", "doc")
    assert entry.reference_number == "1"
    assert entry.first_author_surname == "Smith"


def test_text_adapter_uses_extended_shared_bibliography_headings():
    from core.services.extraction.citation_text_adapter import citation_index_from_pages
    index = citation_index_from_pages([(1, "Prior work [1] applies.\nList of References Cited:\n[1] Smith, J. (2020). Relevant study.")])
    assert len(index.bibliography_entries) == 1
    assert len(index.citation_matches) == 1
