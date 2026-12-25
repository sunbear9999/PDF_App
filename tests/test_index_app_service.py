import sqlite3
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication

from core.db.intelligence_db import IntelligenceDB
from core.services.knowledge.index_app_service import IndexAppService


APP = QCoreApplication.instance() or QCoreApplication([])


class _Project:
    project_filepath = "/project/example.papyrus"

    def __init__(self):
        self._conn = sqlite3.connect(":memory:")
        self.db_intelligence = IntelligenceDB(self)
        self.db_intelligence.init_tables()
        self.sources = [{
            "id": "source:paper",
            "path": "/project/Papers/Bias Paper.pdf",
            "title": "Bias Paper",
            "source_type": "pdf",
        }]

    def list_sources(self, source_type=None, include_removed=False):
        return list(self.sources)


def test_index_status_uses_canonical_per_source_embeddings_and_flexible_names():
    project = _Project()
    service = IndexAppService(SimpleNamespace(), project)
    project.db_intelligence.upsert_stage_status(
        "source:paper", "embeddings", {"status": "complete"}
    )

    # A stale row produced by an older build is not enough to claim indexing.
    initial = service.status_snapshot(["Bias Paper.pdf"])
    assert initial["total_sources"] == 1
    assert initial["is_indexed"] is False

    project.db_intelligence.upsert_artifact_embedding(
        "sentence:one",
        {
            "source_id": "source:paper",
            "status": "complete",
            "embedding_ref_id": "sentence:one",
        },
    )
    ready = service.status_snapshot(["Bias Paper"])
    assert ready["is_indexed"] is True
    assert ready["indexed_sources"] == 1


def test_there_is_one_indexing_path_the_embeddings_stage():
    """The Research Assistant's old Index button and its private indexers are gone for good."""
    from core.llm_manager import LocalLLMManager
    from gui.docks.unified_research.unified_dock import UnifiedResearchDock
    for name in ("index_documents", "index_video_transcript"):
        assert not hasattr(LocalLLMManager, name)
    for name in ("queue_indexing", "_run_indexing"):
        assert not hasattr(IndexAppService, name)
    assert not hasattr(UnifiedResearchDock, "start_indexing")
