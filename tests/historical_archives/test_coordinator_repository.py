from __future__ import annotations

import sqlite3

from plugins.historical_archives.models import (
    ArchiveQuery,
    ArchiveResult,
    ProviderCapabilities,
)
from plugins.historical_archives.persistence.repository import HistoricalArchiveRepository
from plugins.historical_archives.persistence.pack_contributor import HistoricalSearchPackContributor
from plugins.historical_archives.services.coordinator import FederatedSearchCoordinator


class GoodProvider:
    provider_id = "good"
    label = "Good Archive"
    capabilities = ProviderCapabilities()

    def search(self, query, _client, _task_context=None):
        return [ArchiveResult(
            provider_id=self.provider_id,
            provider_record_id=query.original_query,
            result_type="newspaper",
            title=f"Result for {query.original_query}",
            persistent_url=f"https://example.org/{query.original_query}",
            ocr_snippet=query.original_query,
        )]


class BadProvider:
    provider_id = "bad"
    label = "Unavailable Archive"
    capabilities = ProviderCapabilities()

    def search(self, *_args, **_kwargs):
        raise RuntimeError("Provider unavailable")


class TaskContext:
    def __init__(self):
        self.partial = []
        self.progress = []

    def raise_if_cancelled(self):
        pass

    def publish(self, value):
        self.partial.append(value)

    def report(self, current, total, message):
        self.progress.append((current, total, message))


def test_provider_failure_preserves_incremental_success():
    context = TaskContext()
    coordinator = FederatedSearchCoordinator(
        [GoodProvider(), BadProvider()],
        client=object(),
        max_variants_per_provider=1,
    )
    batch = coordinator.search(
        ArchiveQuery(original_query="railroad", max_results=5),
        ["good", "bad"],
        context,
    )
    assert len(batch.results) == 1
    assert batch.errors == {"bad": "Provider unavailable"}
    assert any(item["type"] == "result" for item in context.partial)
    assert any(item["type"] == "provider_error" for item in context.partial)


class DBNamespace:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")

    def register_table(self, name, schema):
        table = name if name.startswith("plugin_") else f"plugin_{name}"
        columns = ", ".join(f"{key} {value}" for key, value in schema.items())
        self.conn.execute(f"CREATE TABLE IF NOT EXISTS {table} ({columns})")

    def execute(self, sql, params=()):
        cursor = self.conn.execute(sql, params)
        self.conn.commit()
        return cursor.fetchall()


class SourcesNamespace:
    def list(self):
        return []


class API:
    def __init__(self):
        self.db = DBNamespace()
        self.sources = SourcesNamespace()


def test_saved_search_round_trip_and_delete():
    api = API()
    HistoricalArchiveRepository.register_tables(api)
    repository = HistoricalArchiveRepository(api)
    query = ArchiveQuery(
        original_query="railroad wreck",
        date_from="1900",
        date_to="1910",
        location="Marble",
    )
    search_id = repository.save_search("Wreck reports", query)
    saved = repository.list_searches()
    assert saved[0]["id"] == search_id
    assert saved[0]["query"] == query
    repository.mark_search_run(search_id, 12)
    assert repository.list_searches()[0]["result_count"] == 12
    repository.delete_search(search_id)
    assert repository.list_searches() == []


def test_saved_search_pack_round_trip():
    source_api = API()
    HistoricalArchiveRepository.register_tables(source_api)
    source_repository = HistoricalArchiveRepository(source_api)
    search_id = source_repository.save_search(
        "Archive search", ArchiveQuery(original_query="washout")
    )
    contributor = HistoricalSearchPackContributor(source_repository)
    payload = contributor.export_items([search_id])
    assert contributor.preview_items(payload)[0].display_name == "Archive search"

    target_api = API()
    HistoricalArchiveRepository.register_tables(target_api)
    target_repository = HistoricalArchiveRepository(target_api)
    target = HistoricalSearchPackContributor(target_repository)
    assert target.import_items(payload, [search_id])
    assert target_repository.list_searches()[0]["query"].original_query == "washout"
