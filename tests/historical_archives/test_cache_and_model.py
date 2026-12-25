from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from plugins.historical_archives.models import ArchiveResult
from plugins.historical_archives.services.cache import ResponseCache
from plugins.historical_archives.ui.result_model import ArchiveResultModel


APP = QApplication.instance() or QApplication([])


def make_result(key):
    return ArchiveResult(
        provider_id="loc",
        provider_record_id=key,
        result_type="newspaper",
        title=f"Page {key}",
        persistent_url=f"https://www.loc.gov/item/{key}",
    )


def test_response_cache_is_bounded_and_clearable(tmp_path):
    cache = ResponseCache(str(tmp_path / "cache.sqlite3"), ttl_seconds=60, max_entries=20)
    for index in range(25):
        cache.set(str(index), {"index": index})
    assert cache.get("24") == {"index": 24}
    assert cache.get("0") is None
    cache.clear()
    assert cache.get("24") is None
    cache.close()


def test_result_model_streams_without_duplicates_and_marks_imported():
    model = ArchiveResultModel()
    one = make_result("1")
    model.append_result(one)
    model.append_result(one)
    assert model.rowCount() == 1
    model.mark_imported(one.provider_key)
    assert model.data(model.index(0, 5)) == "Yes"
