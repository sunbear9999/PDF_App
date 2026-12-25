from pathlib import Path
from types import SimpleNamespace

from plugins.historical_archives.models import ArchiveAsset, ArchiveResult
from plugins.historical_archives.services.importer import ArchiveImportCoordinator


class ImportClient:
    def download(self, _url, path, **_kwargs):
        Path(path).write_bytes(b"archive image")


class FailingOptionalProvider:
    def retrieve_ocr(self, _result, _client, _task_context):
        raise RuntimeError("OCR endpoint timed out")


class ImportRepository:
    def imported_record(self, _provider_key):
        raise RuntimeError("history lookup unavailable")

    def mark_imported(self, _result, _imported, _provenance):
        raise RuntimeError("history database unavailable")


class TaskContext:
    is_cancelled = False

    def __init__(self):
        self.progress = []

    def report(self, current, total, message):
        self.progress.append((current, total, message))


def test_optional_ocr_and_history_failures_do_not_undo_core_import(tmp_path):
    temp_path = tmp_path / "download.jpg"
    imported = SimpleNamespace(
        reused=False,
        path="/project/assets/archive.jpg",
        source_id="source-1",
        checksum="abc123",
    )
    sources = SimpleNamespace(
        requests=[],
        import_file=lambda request, task_context=None: (
            sources.requests.append(request) or imported
        ),
    )
    api = SimpleNamespace(
        config={"max_download_mb": 10, "request_timeout": 5},
        storage=SimpleNamespace(temp_path=lambda _suffix: str(temp_path)),
        sources=sources,
    )
    result = ArchiveResult(
        provider_id="loc",
        provider_record_id="record-1",
        result_type="newspaper",
        title="Railroad report",
        persistent_url="https://www.loc.gov/item/record-1",
        description="Fallback archive description",
        assets=[ArchiveAsset(
            asset_id="asset-1",
            kind="image",
            url="https://tile.loc.gov/page.jpg",
        )],
    )
    task = TaskContext()
    coordinator = ArchiveImportCoordinator(
        api,
        {"loc": FailingOptionalProvider()},
        ImportClient(),
        ImportRepository(),
    )

    outcome = coordinator.import_result(result, task_context=task)

    assert outcome["path"] == imported.path
    assert len(outcome["warnings"]) == 3
    assert "history could not be checked" in outcome["warnings"][0]
    assert "Full archive OCR was unavailable" in outcome["warnings"][1]
    assert "history was not saved" in outcome["warnings"][2]
    assert sources.requests[0]["ocr_blocks"][0]["exact_text"] == result.description
    assert task.progress[-1][2] == "Archive source imported"
    assert not temp_path.exists()
