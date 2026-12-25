"""Executable Phase 0 cases reserved for later overhaul phases.

Strict xfails document reproduced defects without making the release suite red.
Remove the marker when the corresponding implementation lands.
"""
import sqlite3

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.extraction_models import DocumentBlock
from core.models.intelligence_models import ArtifactRecord
from core.services.extraction.date_extraction_service import DateExtractionService
from core.services.intelligence.deterministic_graph_analysis_service import (
    DeterministicGraphAnalysisService,
)


def block(identity, text):
    return DocumentBlock(identity, "s1", 1, "paragraph", text, text)


def test_distinct_same_page_blocks_both_keep_dates():
    dates = DateExtractionService().extract_dates([
        block("b1", "In 1999 we began."),
        block("b2", "The 2002 result."),
    ], "s1")
    assert {"1999", "2002"}.issubset(
        {"".join(c for c in item.exact_text if c.isdigit()) for item in dates}
    )


def test_invalid_calendar_date_is_not_confirmed():
    dates = DateExtractionService().extract_dates([
        block("b1", "February 31, 2020 was announced.")
    ], "s1")
    assert not any(item.normalized_date == "2020-02-31" for item in dates)


def test_year_mention_has_iso_normalized_value():
    dates = DateExtractionService().extract_dates([
        block("b1", "The work began in 1999.")
    ], "s1")
    assert any(item.normalized_date == "1999" for item in dates)


def test_unchanged_date_extraction_has_stable_ids():
    extractor = DateExtractionService()
    inputs = [block("b1", "On March 3, 2002 the study began.")]
    first = extractor.extract_dates(inputs, "s1")
    second = extractor.extract_dates(inputs, "s1")
    assert [item.date_id for item in first] == [item.date_id for item in second]


class _Project:
    def __init__(self):
        self._conn = sqlite3.connect(":memory:")
        self.db_intelligence = IntelligenceDB(self)
        self.db_intelligence.init_tables()

    def list_sources(self, include_removed=False):
        return [{"id": "s1", "path": "/synthetic/a.pdf", "source_type": "pdf"}]


class _Artifacts:
    def __init__(self, pm):
        self.pm = pm

    def query_artifacts(self, query):
        return self.pm.db_intelligence.query_artifacts(query)


def _date_projection(count=1, *, baseline_only=False):
    pm = _Project()
    from core.services.intelligence.artifact_service import ArtifactService
    from tests.services.intelligence.test_event_projection import event
    artifacts = ArtifactService(pm)
    for index in range(count):
        event(artifacts, str(index), text=f'Event {index} in 2020 Alice arrived.', year='2020', mention_names=('Alice',))
    service = DeterministicGraphAnalysisService(project_manager=pm, artifact_service=artifacts)
    return service.run(mode_id="timeline", source_ids=["s1"],
                       params={"baseline_only": baseline_only,
                               "artifact_limit": count}, persist=False)


def test_projection_reads_more_than_first_thousand_artifacts():
    result = _date_projection(1005)
    assert len(result.output["timeline"]) == 1005


def test_baseline_timeline_preview_contains_date_events():
    result = _date_projection(baseline_only=True)
    assert result.output["timeline"]
