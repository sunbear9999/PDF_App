"""Tables are extracted once at ingestion and reused everywhere after.

Covers the canonical path: DocumentExtractionService -> TableExtractionService
-> DataDockService datasets, plus the Data Dock's own extraction worker.
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys
import types
import unittest
from unittest.mock import MagicMock, patch

from core.models.data_dock_models import DataProvenance
from core.registries.data_provider_registry import DataProviderRegistry
from core.services.data.data_dock_service import DataDockService
from core.services.extraction.table_extraction_service import TableExtractionService
from core.models.extraction_models import DocumentBlock

PDF_PATH = "/tmp/paper.pdf"
DOC_ID = "doc_1"


class FakeCache:
    def __init__(self):
        self.store = {}

    def get(self, doc_id, namespace, key):
        return self.store.get((doc_id, namespace, key))

    def set(self, doc_id, namespace, version, key, value):
        self.store[(doc_id, namespace, key)] = value


def service() -> DataDockService:
    return DataDockService(provider_registry=DataProviderRegistry())


class DatasetLookupTests(unittest.TestCase):
    def test_open_dataset_matches_by_source_id_and_by_path(self):
        svc = service()
        state = svc.dataset_from_rows(
            "Table 1", ["A", "B"], [["1", "2"]],
            provenance=DataProvenance(source_id=DOC_ID, source_path=PDF_PATH, pdf_path=PDF_PATH),
        )
        self.assertEqual([s.dataset_id for s in svc.datasets_for_document(DOC_ID)], [state.dataset_id])
        self.assertEqual([s.dataset_id for s in svc.datasets_for_document(source_path=PDF_PATH)], [state.dataset_id])
        self.assertEqual(svc.datasets_for_document("other_doc"), [])

    def test_persisted_dataset_lookup_does_not_change_the_active_dataset(self):
        svc = service()
        stored = service().dataset_from_rows(
            "Stored", ["A"], [["1"]], provenance=DataProvenance(source_id=DOC_ID),
        )
        pm = MagicMock()
        pm.list_data_dock_datasets.return_value = [{"dataset_id": stored.dataset_id, "name": "Stored"}]
        pm.get_data_dock_dataset.return_value = stored
        svc.project_manager = pm
        open_state = svc.new_dataset("Scratch")

        found = svc.datasets_for_document(DOC_ID)

        self.assertEqual([s.dataset_id for s in found], [stored.dataset_id])
        self.assertEqual(svc.active_dataset().dataset_id, open_state.dataset_id)

    def test_dataset_from_rows_pads_short_rows(self):
        svc = service()
        state = svc.dataset_from_rows("Ragged", ["A"], [["1", "2"], ["3"]])
        self.assertEqual(len(state.headers), 2)
        self.assertEqual([len(row) for row in state.rows], [2, 2])


class TableExtractionReuseTests(unittest.TestCase):
    def test_existing_datasets_are_reused_instead_of_reextracted(self):
        dock = service()
        dock.dataset_from_rows(
            "Table 1", ["A", "B"], [["1", "2"]],
            provenance=DataProvenance(source_id=DOC_ID, source_path=PDF_PATH, pdf_path=PDF_PATH, page_number=3),
        )
        svc = TableExtractionService(MagicMock(), FakeCache(), data_dock_service=dock)
        with patch.object(dock, "extract_document") as extract:
            tables = svc.extract_tables(DOC_ID, [], PDF_PATH)

        extract.assert_not_called()
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0].dataset_id, dock.list_datasets()[0]["dataset_id"])
        self.assertEqual(tables[0].headers, ["A", "B"])
        self.assertEqual(tables[0].page_num, 3)

    def test_block_fallback_publishes_a_dataset_to_the_dock(self):
        dock = service()
        svc = TableExtractionService(MagicMock(), FakeCache(), data_dock_service=dock)
        block = DocumentBlock(
            block_id="b1", doc_id=DOC_ID, block_type="table", page_num=0,
            exact_text="Year  Value\n2024  10\n2025  12",
            normalized_text="Year Value 2024 10 2025 12",
        )

        tables = svc.extract_tables(DOC_ID, [block])

        self.assertEqual(len(tables), 1)
        self.assertTrue(tables[0].dataset_id, "fallback table must be published to the data dock")
        state = dock.load_dataset(tables[0].dataset_id)
        self.assertEqual(state.headers, ["Year", "Value"])
        self.assertEqual(state.rows, [["2024", "10"], ["2025", "12"]])
        self.assertEqual(state.provenance.source_id, DOC_ID)

    def test_pdf_path_reaches_the_table_service_from_ingestion(self):
        from core.services.extraction.document_extraction_service import DocumentExtractionService

        des = DocumentExtractionService(MagicMock(), MagicMock(), FakeCache())
        table_svc = MagicMock()
        table_svc.extract_tables.return_value = []
        des.set_table_extraction_service(table_svc)
        with patch.object(des, "_resolve_source", return_value=(PDF_PATH, "pdf")):
            des._extract_and_cache_tables(DOC_ID, [])

        table_svc.extract_tables.assert_called_once_with(DOC_ID, [], PDF_PATH)


class ExtractThreadTests(unittest.TestCase):
    def test_worker_emits_result_ready_not_the_inherited_finished_signal(self):
        from gui.docks.data_dock import DataExtractThread

        fake_fitz = types.ModuleType("fitz")
        fake_fitz.open = lambda path: MagicMock()
        svc = MagicMock()
        svc.extract_document.return_value = ["state"]
        thread = DataExtractThread(svc, PDF_PATH)
        received, errors = [], []
        thread.result_ready.connect(received.append)
        thread.error.connect(errors.append)

        with patch.dict(sys.modules, {"fitz": fake_fitz}):
            thread.run()  # run() directly: no event loop needed for a direct connection

        self.assertEqual(errors, [])
        self.assertEqual(received, [["state"]])
        svc.extract_document.assert_called_once_with(svc.extract_document.call_args[0][0], PDF_PATH, doc_id=PDF_PATH)


if __name__ == "__main__":
    unittest.main()
