from __future__ import annotations

import json
import socket
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from core.events.event_bus import EventBus
from core.models.source_import_models import SourceImportRequest
from core.project_manager import ProjectManager
from core.registries.source_format_registry import SourceFormatRegistry, SourceFormatSpec
from core.services.document.source_import_service import SourceImportService
from core.services.extraction.document_extraction_service import DocumentExtractionService
from core.services.extraction.extraction_cache import ExtractionCache
from core.services.project.project_app_service import ProjectAppService
from core.services.project.network_access_service import (
    NetworkAccessService,
    NetworkAccessError,
    NetworkPermissionError,
    UnsafeNetworkTargetError,
)


def public_dns(*_args, **_kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]


def private_dns(*_args, **_kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]


def test_network_permission_and_ssrf_guards(tmp_path):
    service = NetworkAccessService(str(tmp_path))
    with pytest.raises(NetworkPermissionError):
        service.request("archive", "https://example.org", allowed_hosts=["example.org"])

    service.set_granted("archive", True)
    with pytest.raises(NetworkAccessError, match="background task"):
        service.request("archive", "https://example.org", allowed_hosts=["example.org"])
    with pytest.raises(UnsafeNetworkTargetError):
        service._validate_url("http://example.org", {"example.org"}, False)
    with pytest.raises(UnsafeNetworkTargetError):
        service._validate_url("https://not-declared.example", {"example.org"}, False)
    with patch("socket.getaddrinfo", private_dns):
        with pytest.raises(UnsafeNetworkTargetError):
            service._validate_url("https://example.org", {"example.org"}, False)
    with patch("socket.getaddrinfo", public_dns):
        service._validate_url("https://sub.example.org/path", {"example.org"}, False)

    reloaded = NetworkAccessService(str(tmp_path))
    assert reloaded.is_granted("archive")


def test_atomic_source_import_attaches_ocr_citation_and_deduplicates(tmp_path):
    pm = ProjectManager()
    registry = SourceFormatRegistry()
    registry.register(SourceFormatSpec(
        source_type="image",
        label="Image",
        category="image",
        extensions=[".jpg"],
        mime_types=["image/jpeg"],
    ))
    pm.set_source_format_registry(registry)
    project_path = tmp_path / "archive.pdfproj"
    pm.create_project(str(project_path))
    bus = EventBus.get_instance()
    extraction = DocumentExtractionService(pm, bus, ExtractionCache(pm))
    service = SourceImportService(pm, extraction, bus)
    source = tmp_path / "download.jpg"
    Image.new("RGB", (2, 2), "white").save(source, format="JPEG")
    added_events = []
    citation_refreshes = []
    def on_added(event, payload):
        added_events.append((event, payload))
    def on_citation(intent, payload):
        citation_refreshes.append((intent, payload))
    bus.source_added.connect(on_added)
    bus.citation_action_requested.connect(on_citation)
    request = SourceImportRequest(
        local_path=str(source),
        source_type="image",
        title="../../Unsafe title",
        preferred_filename="../../page.jpg",
        provenance={
            "provider": "loc",
            "provider_record_id": "sn123:1903:4",
            "stable_record_url": "https://www.loc.gov/item/example",
        },
        citation={
            "title": "Railroad wreck report",
            "journal": "Evening Star",
            "year": "1903",
            "url": "https://www.loc.gov/item/example",
        },
        ocr_blocks=[{"page_num": 0, "text": "The railroad wreck near Marble."}],
    )

    imported = service.import_source(request)
    assert Path(imported.path).is_file()
    assert Path(imported.path).name == "page.jpg"
    assert str(Path(imported.path).resolve()).startswith(str(project_path) + "_assets")
    assert extraction.get_blocks(imported.path)[0].exact_text.startswith("The railroad")
    assert pm.get_citation(imported.path)["journal"] == "Evening Star"
    metadata = pm.get_source_record_by_path(imported.path)["metadata"]
    assert metadata["archive_provenance"]["provider"] == "loc"
    assert added_events and added_events[-1][1].path == imported.path
    assert citation_refreshes

    duplicate = service.import_source(request)
    assert duplicate.reused is True
    assert duplicate.path == imported.path
    bus.source_added.disconnect(on_added)
    bus.citation_action_requested.disconnect(on_citation)


def test_import_rejects_when_no_project_is_open(tmp_path):
    pm = ProjectManager()
    bus = EventBus.get_instance()
    extraction = DocumentExtractionService(pm, bus, ExtractionCache(pm))
    service = SourceImportService(pm, extraction, bus)
    source = tmp_path / "page.jpg"
    source.write_bytes(b"data")
    with pytest.raises(RuntimeError, match="Open a Papyrus project"):
        service.import_source(SourceImportRequest(local_path=str(source), source_type="image"))


def test_import_rejects_disguised_html_asset(tmp_path):
    pm = ProjectManager()
    pm.create_project(str(tmp_path / "project.pdfproj"))
    bus = EventBus.get_instance()
    extraction = DocumentExtractionService(pm, bus, ExtractionCache(pm))
    service = SourceImportService(pm, extraction, bus)
    source = tmp_path / "page.jpg"
    source.write_text("<html><script>alert(1)</script></html>", encoding="utf-8")
    with pytest.raises(ValueError, match="valid supported image"):
        service.import_source(SourceImportRequest(local_path=str(source), source_type="image"))


def test_save_as_relinks_project_owned_archive_sources(tmp_path):
    pm = ProjectManager()
    registry = SourceFormatRegistry()
    registry.register(SourceFormatSpec(
        source_type="image",
        label="Image",
        category="image",
        extensions=[".jpg"],
        mime_types=["image/jpeg"],
    ))
    pm.set_source_format_registry(registry)
    original_project = tmp_path / "original.pdfproj"
    copied_project = tmp_path / "copy.pdfproj"
    pm.create_project(str(original_project))
    bus = EventBus.get_instance()
    extraction = DocumentExtractionService(pm, bus, ExtractionCache(pm))
    import_service = SourceImportService(pm, extraction, bus)
    source = tmp_path / "page.jpg"
    Image.new("RGB", (2, 2), "white").save(source, format="JPEG")
    imported = import_service.import_source(SourceImportRequest(
        local_path=str(source),
        source_type="image",
        preferred_filename="page.jpg",
        ocr_blocks=[{"text": "Original archive OCR", "page_num": 0}],
    ))

    app_service = ProjectAppService(pm, None)
    app_service._save_project_as(str(copied_project))

    records = pm.list_sources()
    assert len(records) == 1
    copied_source = records[0]["path"]
    assert copied_source.startswith(str(copied_project) + "_assets")
    assert Path(copied_source).is_file()
    assert not copied_source == imported.path
    assert extraction.get_blocks(copied_source)[0].exact_text == "Original archive OCR"
    bus.project_action_requested.disconnect(app_service._handle_intent)
