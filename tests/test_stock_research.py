"""Deterministic stock plugin and host boundary tests. No HTTP is sent."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.events.event_bus import EventBus
from core.plugins.papyrus_api import PapyrusAPI
from core.plugins.plugin_db_registry import PluginTableRegistry
from core.project_manager import ProjectManager
from core.registries.source_format_registry import SourceFormatRegistry, SourceFormatSpec
from core.services.document.source_import_service import SourceImportService
from plugins.stock_research.edgar import Edgar, FilingImporter
from plugins.stock_research.facts import company_facts
from plugins.stock_research.models import Instrument, Lot, Position, Quote, position_metrics
from plugins.stock_research.quotes import QuoteService, TWELVE
from plugins.stock_research.repository import Repository, register_tables

ACME = Instrument("ACME", "Acme Corp.", "NYSE", "0000000123", "USD")
STAMP = datetime(2026, 12, 1, 15, tzinfo=timezone.utc)
D = Decimal


@pytest.fixture
def project(tmp_path):
    pm = ProjectManager()
    pm.create_project(str(tmp_path / "stock.pdfproj"))
    api = PapyrusAPI(SimpleNamespace(project_manager=pm, user_data_dir=str(tmp_path)), "stock_test")
    register_tables(api.db)
    repo = Repository(api.db, api.db.project_token())
    repo.initialize()
    yield pm, api, repo
    PluginTableRegistry.get_instance().remove_by_plugin("stock_test")
    pm._conn.close()


def make_position(mode="holding"):
    return Position("pos", "node", ACME, mode, STAMP.isoformat(), D("12.00"), TWELVE, "USD")


def test_exact_position_math_and_watch_semantics():
    position = make_position()
    lots = [Lot("buy", "2026-01-01", D("4.25"), D("8"), D("1")),
            Lot("buy", "2026-02-01", D("0.75"), D("12"), D("1"))]
    quote = Quote(STAMP, D("13.50"), "USD", TWELVE)
    result = position_metrics(position, lots, quote)
    assert (result.shares, result.basis, result.value, result.change, result.percent, result.per_share) == (
        D("5"), D("45"), D("67.50"), D("22.50"), D("50"), D("4.50"))
    result = position_metrics(position, [*lots, Lot("sell", "2026-03-01", D("4.25"), D("11"), D("2"))], quote)
    assert (result.basis, result.realized) == (D("10"), D("9.75"))
    watching = position_metrics(make_position("watching"), [], quote)
    assert (watching.change, watching.value, watching.basis, watching.per_share, watching.percent) == (
        None, None, None, D("1.50"), D("12.50"))
    fake = Quote(STAMP, D("99"), "USD", "mock/offline")
    assert position_metrics(position, lots, fake).value is None
    assert position_metrics(make_position("watching"), [], fake).percent is None


def test_single_flight_and_stale_preservation(project):
    _, _, repo = project
    provider = Mock(name="fixture")
    provider.name = TWELVE
    sent, release = Event(), Event()
    now = [STAMP]

    def get_quote(*_):
        sent.set()
        assert release.wait(3)
        return Quote(STAMP, D("12.34567"), "USD", TWELVE)

    provider.quote.side_effect = get_quote
    service = QuoteService(repo, provider, ttl_seconds=60, clock=lambda: now[0])
    context = Mock()
    repo.add_position(make_position(), Lot("buy", "2026-01-01", D("3"), D("5")))
    with ThreadPoolExecutor(3) as pool:
        first = pool.submit(service.refresh, ACME, context)
        assert sent.wait(3)
        second = pool.submit(service.refresh, ACME, context)
        release.set()
        assert first.result(3) == second.result(3)
    assert provider.quote.call_count == 1
    now[0] += timedelta(minutes=2)
    provider.quote.side_effect = OSError("offline")
    state = service.refresh(ACME, context, force=True)
    assert state.offline and state.stale and state.quote.price == D("12.34567")
    assert repo.positions()[0].added_price == D("12.00")
    assert len(repo.series(ACME.key, TWELVE)) == 1


def _submissions(forms):
    return {
        "accessionNumber": [f"0000000123-26-{i:06d}" for i in range(len(forms))],
        "form": forms, "filingDate": [f"2026-11-{i + 1:02d}" for i in range(len(forms))],
        "reportDate": ["2026-09-30"] * len(forms), "primaryDocument": ["filing.htm"] * len(forms),
    }


def test_edgar_import_dedup_and_amendments_use_real_source_pipeline(project, tmp_path):
    pm, api, repo = project
    registry = SourceFormatRegistry()
    registry.register(SourceFormatSpec(source_type="html", label="HTML", category="document", extensions=[".htm", ".html"]))
    pm.set_source_format_registry(registry)
    api._core.source_import_service = SourceImportService(pm, Mock(), EventBus.get_instance())
    api._core.user_data_dir = str(tmp_path)
    net = Mock()
    forms = ["10-K", "10-K/A", "10-Q", "10-Q", "10-Q", "10-Q", "8-K", "8-K", "8-K", "8-K", "8-K", "DEF 14A"]
    recent = _submissions(forms)
    net.get_bytes.return_value = SimpleNamespace(content=json.dumps(
        {"filings": {"recent": recent, "files": []}}).encode())
    net.download.side_effect = lambda _url, path, **_: Path(path).write_text("<html><body>Same text</body></html>")
    headers = "Fixture Research admin@example.com"
    edgar = Edgar(net, headers)
    importer = FilingImporter(api, repo, edgar)
    ctx = Mock(cancel_check=lambda: False)
    first, failures, capped = importer.run(ACME, ctx)
    assert not failures and not capped
    assert len(first) == 9
    assert [filing.form for filing, _ in first].count("10-Q") == 3
    assert all(filing.form != "10-K/A" for filing, _ in first)
    again, failures, _ = importer.run(ACME, ctx)
    assert first == again and not failures
    amendment, failures, _ = importer.run(ACME, ctx, (2026, 2026), {"10-K/A"})
    assert not failures and len(amendment) == 1
    assert amendment[0][0].source_id not in {filing.source_id for filing, _ in first}
    assert net.download.call_count == 10
    assert net.get_bytes.call_args.kwargs["headers"] == {"User-Agent": headers}
    imported = repo.filings(ACME.cik)
    assert len({item.accession for item in imported}) == 10
    assert {item["name"] for item in api.tags.get_for_doc(amendment[0][1])} == {"ACME", "10-K/A"}


def test_savepoint_rollback_and_old_project_token(project, tmp_path):
    pm, api, repo = project
    with pytest.raises(RuntimeError, match="abort"):
        with repo.transaction() as cursor:
            cursor.execute("UPDATE plugin_stock_schema SET version = 99")
            raise RuntimeError("abort")
    repo.initialize()
    pm.create_project(str(tmp_path / "new.pdfproj"))
    with pytest.raises(RuntimeError, match="project changed"):
        repo.positions()
    replacement = Repository(api.db, api.db.project_token())
    replacement.initialize()
    assert replacement.positions() == []


def test_xbrl_rows_preserve_periods_accession_units_and_zero():
    document = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        {"val": 0, "start": "2026-01-01", "end": "2026-03-31", "form": "10-Q", "accn": "one"},
        {"val": 10, "start": "2025-01-01", "end": "2026-03-31", "form": "10-K/A", "accn": "two"},
    ]}}}}}
    rows = company_facts(document, {"one": "source"})
    assert rows[0][2:9] == ("0", "USD", "2026-01-01", "2026-03-31", "10-Q", "one", "source")
    assert rows[1][4] == "2025-01-01"
    assert rows[2][-1] == "No comparable filing fact"


def test_desktop_add_chart_project_reopen_and_plugin_reload(tmp_path):
    root = Path(__file__).resolve().parents[1]
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", XDG_DATA_HOME=str(tmp_path / "data"))
    environment.pop("TWELVEDATA_API_KEY", None)
    result = subprocess.run(
        [sys.executable, str(root / "tests/fixtures/stock_plugin_smoke.py"), str(tmp_path)],
        cwd=root, env=environment, capture_output=True, text=True, timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Stock plugin UI smoke passed" in result.stdout
