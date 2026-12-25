"""S16: neutral case citations, numbered paragraphs in judgments, and links between judgments."""
import json
import sqlite3
from types import SimpleNamespace

from core.models.extraction_models import DocumentBlock, InTextCitation, SourceLocation
from core.services.extraction.in_text_citation_extractor import InTextCitationExtractor
from core.services.extraction.legal_citation_patterns import authority_key
from core.services.extraction.neutral_citations import known_courts, neutral_citations, paragraph_label_spans
from core.services.intelligence.citation_authority import citation_authorities


def _block(index, text, page=0):
    return DocumentBlock(block_id=f"d_p{page}_b{index}", doc_id="d", page_num=page, block_type="paragraph",
                         exact_text=text, normalized_text=text)


def test_neutral_citations_need_a_bracketed_year_a_case_name_or_a_known_court():
    text = "As held in [2019] UKSC 5 and Smith v Jones 2019 SCC 12; see [2020] EWCA Civ 214."
    assert [c.key for c in neutral_citations(text)] == [
        "neutral|2019|uksc|5", "neutral|2019|scc|12", "neutral|2020|ewcaciv|214"]
    assert neutral_citations("In 2020 COVID 19 cases rose; in 2024 Trump 2 rallies; on 1990 June 4.") == []
    assert neutral_citations("the Protectorate Act 2025 Article 20 applies") == []
    assert neutral_citations("the 2025 SDSC 14 decision") == []
    assert [c.key for c in neutral_citations("the 2025 SDSC 14 decision", known_courts(["[2024] SDSC 1"]))] == [
        "neutral|2025|sdsc|14"]
    assert authority_key("[2025] SDSC 09") == authority_key("2025 SDSC 9") == "neutral|2025|sdsc|9"
    assert authority_key("450 U.S. 544") == "450|us|544"


def test_judgment_paragraph_numbers_are_labels_only_when_they_count_up():
    judgment = [_block(i, f"[{n}] Paragraph text.") for i, n in enumerate([1, 2, 3, 1, 2])]
    assert len(paragraph_label_spans(judgment)) == 5           # a dissent restarts at [1]
    paper = [_block(0, "[12] proposed a method."), _block(1, "[3] extended it."), _block(2, "[40] disagreed.")]
    assert paragraph_label_spans(paper) == set()               # a numbered-citation paper keeps its marks


def test_a_judgment_yields_case_citations_not_paragraph_numbers():
    blocks = [_block(0, "Smith v SD 2026 SDSC 21"),
              _block(1, "[1] The court in Jones v SD [2025] SDSC 9 [14] held this."),
              _block(2, "[2] As established at [6], the rule applies."),
              _block(3, "[3] We follow 2025 SDSC 9.")]
    found = InTextCitationExtractor().extract(blocks, "d")
    assert {c.citation_type for c in found} == {"legal"}
    assert [c.raw_text for c in found] == ["2026 SDSC 21", "[2025] SDSC 9", "2025 SDSC 9"]


def test_the_self_citation_is_the_one_in_the_title_else_the_first_in_the_caption():
    def cite(cid, raw, block):
        return InTextCitation(cid, "d", raw, "legal", location=SourceLocation(doc_id="d", page_num=0, block_id=f"d_p0_b{block}", char_start=0, char_end=len(raw)))
    index = SimpleNamespace(in_text_citations=[cite("a", "[2025] SDSC 9", 0), cite("b", "2026 SDSC 21", 1)])
    keys, own = citation_authorities(index, {"title": "Smith v SD 2026 SDSC 21.pdf"})
    assert own == "b" and keys["a"] == "neutral|2025|sdsc|9"
    assert citation_authorities(index, {"title": "judgment.pdf"})[1] == "a"


def test_a_citation_of_another_project_judgment_links_to_its_self_citation():
    from core.db.document_link_queries import cited_sources
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE sources (id TEXT, path TEXT, title TEXT)")
    conn.execute("CREATE TABLE intelligence_artifacts (artifact_id TEXT, source_id TEXT, artifact_type TEXT, "
                 "locator_json TEXT, metadata_json TEXT, status TEXT, review_state TEXT)")
    conn.executemany("INSERT INTO sources VALUES (?,?,?)", [("A", "/a.pdf", "A v SD 2026 SDSC 21.pdf"),
                                                            ("B", "/b.pdf", "Jones v SD 2025 SDSC 9.pdf")])
    rows = [("c1", "A", {"page": 2}, {"authority": "neutral|2025|sdsc|9"}),
            ("c2", "A", {"page": 0}, {"authority": "neutral|2026|sdsc|21", "self_citation": True}),
            ("c3", "A", {"page": 2}, {"authority": "neutral|2024|sdsc|1"}),                 # not in the project
            ("t1", "B", {"page": 0}, {"authority": "neutral|2025|sdsc|9", "self_citation": True,
                                      "context_text": "Jones v SD 2025 SDSC 9"})]
    conn.executemany("INSERT INTO intelligence_artifacts VALUES (?,?,'in_text_citation',?,?,'complete','unreviewed')",
                     [(a, s, json.dumps(l), json.dumps(m)) for a, s, l, m in rows])
    found = cited_sources(SimpleNamespace(_conn=conn), "A", [2])
    assert [(row["artifact_id"], row["cited"][0]["source_id"], row["cited"][0]["artifact_id"]) for row in found] == [
        ("c1", "B", "t1")]


def test_a_plugin_can_replace_the_case_name_cues():
    from core.registries.pattern_detector_registry import PatternDetectorRegistry, PatternPack
    from core.services.extraction.neutral_citations import CUE_PACK, cues_from
    registry = PatternDetectorRegistry()
    registry.seed_builtin_packs()
    assert neutral_citations("Decision Müller gegen Bund 2021 BGer 4", cues=cues_from(registry)) == []
    registry.register(PatternPack(CUE_PACK, "German case cues", [r"\bgegen\s"], [CUE_PACK], plugin_id="de"))
    assert [c.key for c in neutral_citations("Decision Müller gegen Bund 2021 BGer 4", cues=cues_from(registry))] == [
        "neutral|2021|bger|4"]
