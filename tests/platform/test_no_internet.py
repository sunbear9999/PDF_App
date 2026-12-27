"""The main app never uses the internet by itself; plugins only after the user allows it."""
from __future__ import annotations

import re
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
OPENS_CONNECTIONS = re.compile(
    r"^\s*(?:import|from)\s+(?:requests|urllib\.request|urllib3|http\.client|httpx|aiohttp|websockets?|ftplib|smtplib"
    r"|huggingface_hub|socket)\b|\bQNetworkAccessManager\b|\bhf://", re.MULTILINE)

LOCAL_PROGRAMS = {"core/llm_manager.py", "core/backends/ollama_backend.py", "core/backends/llamacpp_backend.py",
                  "core/backends/llamacpp_embeddings.py", "core/utils/local_services.py"}
INSTALLS_THE_USER_STARTS = {"core/utils/resumable_download.py"}
PLUGIN_GATE = {"core/services/project/network_access_service.py"}
NO_CONNECTION = {"core/selfcheck.py",                               # refuses connections in a check
                 "core/services/system/capability_facts.py"}        # looks in a folder on this computer
GATED_PLUGIN_FILES = {"plugins/locallaws/law_manager.py", "plugins/zotero/zotero_sync_adapter.py"}


def _files_with_connections(*folders):
    files = [path for folder in folders for path in (ROOT / folder).rglob("*.py")]
    return {path.relative_to(ROOT).as_posix() for path in files
            if OPENS_CONNECTIONS.search(path.read_text(encoding="utf-8"))}


@pytest.fixture
def no_network(monkeypatch):
    tried = []

    def refuse(*args, **_kwargs):
        tried.append(args[-1] if args else "")
        raise OSError("no network in this test")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    return tried


def test_only_known_files_can_open_a_connection():
    known = LOCAL_PROGRAMS | INSTALLS_THE_USER_STARTS | PLUGIN_GATE | NO_CONNECTION
    assert _files_with_connections("core", "gui") - known == set()


def test_plugins_use_the_permission_gate():
    assert _files_with_connections("plugins") - GATED_PLUGIN_FILES == set()


def test_reading_the_details_of_a_pdf_with_a_doi_stays_on_this_computer(tmp_path, no_network):
    import fitz
    from core.citation_manager import CitationManager
    path = str(tmp_path / "paper.pdf")
    with fitz.open() as doc:
        doc.new_page().insert_text((72, 72), "https://doi.org/10.1000/example.1")
        doc.set_metadata({"title": "Stored title", "author": "Ada Example"})
        doc.save(path)
    found = CitationManager(None).extract_metadata(path)
    assert (found["title"], found["authors"], found["doi"]) == ("Stored title", "Ada Example", "10.1000/example.1")
    assert no_network == []


def _laws(tmp_path, allowed):
    from plugins.locallaws.law_manager import LocalLawManager
    manager = LocalLawManager.__new__(LocalLawManager)
    manager.api = SimpleNamespace(network=SimpleNamespace(is_allowed=allowed), notify=lambda *a, **k: None)
    manager.download_dir = str(tmp_path)
    return manager


def test_law_downloads_wait_for_permission(tmp_path, no_network):
    from plugins.locallaws.law_manager import NETWORK_OFF
    laws = _laws(tmp_path, allowed=False)
    answers = [laws.stream_bulk_caselaw("scotus", "key"),
               laws.index_courtlistener_caselaw("scotus", "privacy", 5, "key"),
               laws.index_real_jurisdiction("tx", "austin"),
               laws._index_subject_single("tx", "noise", lambda *_: None, lambda: False)]
    assert [answer["error"] for answer in answers] == [NETWORK_OFF] * 4 and no_network == []


def test_zotero_account_upload_waits_for_permission():
    from plugins.zotero.zotero_sync_adapter import WEB_ACCESS_OFF, PyZoteroClient
    allowed, made = [False], []
    client = PyZoteroClient(library_id="1", api_key="k", zotero_factory=lambda *a: made.append(a) or object(),
                            web_allowed=lambda: allowed[0], local_api_base_url="http://127.0.0.1:1/")
    assert client.probe().message == WEB_ACCESS_OFF and not client.can_write()
    with pytest.raises(RuntimeError, match="Internet access is off"):
        client._remote_client()
    assert made == []
    allowed[0] = True
    client.probe()
    assert client.can_write() and client._remote_client() is not None
    allowed[0] = False                      # taking the permission back works at once
    assert not client.can_write()


def test_pages_inside_the_app_block_websites():
    from PySide6.QtCore import QUrl
    from gui.utils.offline_web import OfflineGuard
    blocked = []
    guard = OfflineGuard()
    for address in ("https://example.com/a.png", "http://example.com", "wss://example.com", "file:///a.png", "data:,x"):
        guard.interceptRequest(SimpleNamespace(requestUrl=lambda u=address: QUrl(u), block=lambda _on, u=address: blocked.append(u)))
    assert blocked == ["https://example.com/a.png", "http://example.com", "wss://example.com"]
