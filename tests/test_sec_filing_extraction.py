"""Offline fixtures for the stock plugin and its scoped Papyrus integrations."""
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.events.event_bus import EventBus
from core.plugins.papyrus_api import PapyrusAPI
from core.plugins.plugin_db_registry import PluginTableRegistry
from core.project_manager import ProjectManager
from core.services.extraction.document_extraction_service import DocumentExtractionService
from core.services.extraction.extraction_cache import ExtractionCache
from core.services.extraction.pdf_layout_parser import DocumentParserRegistry
from core.services.intelligence.artifact_service import ArtifactService
from plugins.stock_research.backend.extraction.edgar_exhibits import parse_index
from plugins.stock_research.backend.extraction.filing_sections import html_blocks, sections_for
from plugins.stock_research.backend.extraction.filing_signals import extract_signals
from plugins.stock_research.backend.extraction.footnote_refs import resolve_references
from plugins.stock_research.backend.extraction.service import FilingExtraction
from plugins.stock_research.backend.extraction.source_parser import PARSER, parse_document
from plugins.stock_research.backend.extraction.storage import PARSER_VERSION, register_tables
from plugins.stock_research.backend.extraction.xbrl_tables import company_facts, html_tables, number
from plugins.stock_research.models import Filing
from plugins.stock_research.repository import register_tables as register_stock_tables

FIXTURES = Path(__file__).parent / "fixtures" / "stock_filings"
ORIGINAL = "0000000123-26-000001"
AMENDMENT = "0000000123-26-000002"
CIK = "0000000123"


def read(name):
    return (FIXTURES / name).read_text()


def analyze(name, form):
    source = read(name)
    soup, blocks, lines = html_blocks(source)
    return soup, blocks, sections_for(blocks, form, len(source)), lines


def test_item_sections_notes_and_financial_signals():
    _, blocks, sections, _ = analyze("10k.html", "10-K")
    keys = {section.code: section for section in sections}
    assert keys["1A"].kind == "risk_factors" and keys["1A"].line_start == 8
    assert keys["7"].kind == "mda" and keys["8"].kind == "financials"
    assert keys["9A"].kind == "controls"
    assert keys["NOTE.7"].parent == "8"
    assert all("Hidden" not in block.text for block in blocks)
    refs = list(resolve_references(blocks, sections))
    assert [(r["target"], r["target_char_start"]) for r in refs] == [("NOTE.7", keys["NOTE.7"].start)]
    signals = list(extract_signals(blocks, sections))
    assert any(s["kind"] == "customer_concentration" and s["comparator"] == ">" for s in signals)
    assert any(s["kind"] == "quantitative_fact" and s["figures"][0]["value"] == Decimal("14.5") for s in signals)
    assert any(s["kind"] == "boilerplate" for s in signals)
    assert any(s["kind"] == "subsidiary" and "North Valley" in s["name"] for s in signals)
    _, blocks, sections, _ = analyze("8k.html", "8-K/A")
    assert {section.code for section in sections} == {"COVER", "1.01", "2.02", "5.02", "8.01"}
    assert any(s.get("name") == "Dana Miller" and s["section"] == "5.02" for s in extract_signals(blocks, sections))


def test_quarterly_parts_and_proxy_sections():
    markup = """<h2>Part I</h2><h3>Item 1. Financial Statements</h3><p>Operating results and cash flows.</p>
    <h3>Item 2. Management's Discussion and Analysis</h3><p>Review of performance.</p>
    <h2>Part II</h2><h3>Item 1. Legal Proceedings</h3><p>Litigation update.</p>
    <h3>Item 1A. Risk Factors</h3><p>Supply risks.</p>"""
    _, blocks, _ = html_blocks(markup)
    assert {"I.1", "I.2", "II.1", "II.1A"} <= {s.code for s in sections_for(blocks, "10-Q")}
    _, blocks, _ = html_blocks("<h2>Executive Compensation</h2><p>Description</p><h2>Corporate Governance</h2>"
                               "<p>Board membership</p><h2>Security Ownership</h2><p>Management and directors</p>")
    assert {"COMPENSATION", "GOVERNANCE", "OWNERSHIP"} <= {s.code for s in sections_for(blocks, "DEF 14A")}


def test_decimal_table_values_and_xbrl_restatements():
    assert number("(1,245)") == Decimal("-1245")
    assert number("—") is None
    soup, _, sections, lines = analyze("10k.html", "10-K")
    capex, per_share = list(html_tables(soup, sections, lines))
    assert (capex["value"], capex["scale"], capex["unit"], capex["note_refs"]) == (
        Decimal("-1245000000"), Decimal("1000000"), "USD", ["NOTE.7"])
    assert (per_share["value"], per_share["scale"], per_share["unit"]) == (Decimal("4.75"), Decimal(1), "USD/share")
    rows = company_facts(json.loads(read("companyfacts.json"), parse_float=Decimal))
    changed = [row for row in rows if row["restated"]]
    assert [(row["value"], row["accession_number"], row["previous_accession"]) for row in changed] == [
        (Decimal("123456790.125"), AMENDMENT, ORIGINAL)]
    assert any(row["metric"] == "OperatingCashFlow" and row["value"] == Decimal("1250000") for row in rows)


@pytest.fixture
def pipeline(tmp_path):
    pm = ProjectManager()
    pm.create_project(str(tmp_path / "sec.pdfproj"))
    bus = EventBus.get_instance()
    extraction = DocumentExtractionService(pm, bus, ExtractionCache(pm))
    parsers = DocumentParserRegistry()
    extraction.set_parser_registry(parsers)
    artifacts = ArtifactService(pm, extraction)
    core = SimpleNamespace(project_manager=pm, user_data_dir=str(tmp_path), artifact_service=artifacts,
                           document_parser_registry=parsers, document_extraction_service=extraction)
    api = PapyrusAPI(core, "stock_research")
    register_stock_tables(api.db)
    register_tables(api.db)
    api.register_source_parser("sec_html", PARSER_VERSION, parse_document)
    edgar = Mock()
    service = FilingExtraction(api, api.db.project_token(), edgar)
    service.repo.initialize()
    yield pm, api, service, edgar
    bus.extraction_action_requested.disconnect(extraction._on_intent)
    PluginTableRegistry.get_instance().remove_by_plugin("stock_research")
    pm._conn.close()


def _install(pm, tmp_path, filename, fixture, accession=None, form=""):
    path = tmp_path / filename
    path.write_text(read(fixture))
    metadata = {}
    if accession:
        metadata = {"archive_provenance": {"provider": "sec_edgar", "provider_record_id": accession},
                    "ticker": "ACME", "cik": CIK, "accession_number": accession, "form_type": form,
                    "document_parser": PARSER}
    assert pm.add_source(str(path), "html", metadata)
    return pm.get_source_record_by_path(str(path))


def test_scoped_import_preserves_amendment_and_reparses_from_archive(pipeline, tmp_path):
    pm, api, service, edgar = pipeline
    ctx = Mock()
    unrelated = _install(pm, tmp_path, "article.html", "10k.html")
    assert service.reparse(unrelated["id"], task_context=ctx)["status"] == "skipped"
    first = _install(pm, tmp_path, "filing.html", "10k.html", ORIGINAL, "10-K")
    second = _install(pm, tmp_path, "amended.html", "10k.html", AMENDMENT, "10-K/A")
    from core.services.intelligence.source_anchor_resolver import SourceAnchorResolver
    resolver = SourceAnchorResolver(pm, api._core.artifact_service, api.extraction)
    for source in (first, second):
        result = service.reparse(source["id"], task_context=ctx)
        assert result["status"] == "parsed" and result["sections"] >= 7
        assert result["tables"][0]["note_anchors"][0]["section"] == "NOTE.7"
        anchor = result["tables"][0]["note_anchors"][0]
        canonical = next(block for block in api.extraction.get_blocks(source["id"])
                         if block.block_id == anchor["locator"]["block_id"])
        assert canonical.exact_text == "Note 7 — Debt"
        target = resolver.resolve(anchor["artifact_id"]).to_dict()
        assert target["precision"] == "exact" and target["spans"][0]["quote"] == "Note 7 — Debt"
        assert any(row["metadata"]["item_code"] == "1A" for row in api.intelligence.get_all_artifacts(
            source["id"], {"artifact_type": "stock_research.filing_excerpt"}))
    with api.db.transaction(service.repo.token) as cur:
        assert set(cur.execute("SELECT accession_number FROM plugin_stock_filing_sections").fetchall()) == {
            (ORIGINAL,), (AMENDMENT,)}
    assert service.reparse(first["id"], task_context=ctx, force=False)["status"] == "current"
    assert service.archive.primary(ORIGINAL, Path(first["path"]).read_bytes(), ".html").is_file()
    Path(first["path"]).unlink()
    assert service.reparse(first["id"], task_context=ctx)["status"] == "parsed"
    tagged = _install(pm, tmp_path, "ticker-company.html", "10k.html")
    tag_id = pm.create_tag("ticker:ACME", "#888888")
    pm.assign_tag_to_doc(tagged["path"], tag_id)
    assert service.reparse(tagged["id"], task_context=ctx)["status"] == "parsed"
    assert not edgar.mock_calls


def test_exhibit_index_links_and_archived_facts(pipeline, tmp_path):
    pm, api, service, edgar = pipeline
    # Exercise the import boundary using the real source service.
    from core.registries.source_format_registry import SourceFormatRegistry, SourceFormatSpec
    from core.services.document.source_import_service import SourceImportService

    formats = SourceFormatRegistry()
    formats.register(SourceFormatSpec(source_type="html", label="HTML", category="document",
                                      extensions=[".htm", ".html"]))
    pm.set_source_format_registry(formats)
    api._core.source_import_service = SourceImportService(pm, api.extraction, EventBus.get_instance())
    primary = _install(pm, tmp_path, "8k.html", "8k.html", ORIGINAL, "8-K")
    filing = Filing(ORIGINAL, "ACME", CIK, "8-K", "2026-01-12", "", "", primary["id"])
    index = read("8k-index.html")
    assert {ex.code for ex in parse_index(index)} == {"EX-99.1", "EX-10.2", "EX-2.1"}
    service.archive.write(service.archive.index(ORIGINAL), index.encode())
    service.archive.write(service.archive.exhibit(ORIGINAL, "earnings.htm"), b"<p>Quarterly earnings release</p>")
    sources, errors = service.edgar_exhibits(primary["id"], filing, task_context=Mock(cancel_check=lambda: False))
    assert len(sources) == 1 and not errors
    exhibit = api.sources.get(sources[0])
    assert exhibit["metadata"]["parent_source_id"] == primary["id"]
    assert exhibit["metadata"]["accession_number"] == ORIGINAL
    assert {tag["name"] for tag in api.tags.get_for_doc(exhibit["path"])} == {"ACME", "EX-99.1"}
    assert service.repo.child_source(primary["id"], "earnings.htm")[0] == exhibit["id"]
    service.archive.write(service.archive.json_path(f"companyfacts:{CIK}"), read("companyfacts.json").encode())
    assert any(row["restated"] for row in service.facts(CIK, task_context=Mock(), fetch=False))
    assert not edgar.mock_calls


def test_reading_list_passages_exclude_boilerplate_and_keep_item_metadata(pipeline, tmp_path):
    pm, api, service, _ = pipeline
    from core.services.intelligence.reading_list.term_matching import MatchEnv, _word_hits
    from core.services.intelligence.reading_list.units import UnitResolver

    source = _install(pm, tmp_path, "filing.html", "10k.html", ORIGINAL, "10-K")
    api.intelligence.register_artifact_type("filing_excerpt", {"reading_list_passage": True})
    service.reparse(source["id"], task_context=Mock())
    db = pm.db_intelligence
    sources = {source["id"]: source}
    env = MatchEnv(db, UnitResolver(db, sources), {source["id"]}, {"body", "notes"},
                   extra_word_types=api._core.artifact_service.reading_list_passage_types())
    assert any(hit.section.startswith("7 >") for hit in _word_hits(env, "share repurchase", 0))
    assert not _word_hits(env, "forward looking", 0)
    assert any(receipt["kind"] == "customer_concentration" for receipt in service.claim_receipts(source["id"], "1A"))
