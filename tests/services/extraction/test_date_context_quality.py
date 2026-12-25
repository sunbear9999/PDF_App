"""Context negatives and true event dates from the Phase 4 field reports."""
import sqlite3

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.extraction_models import DocumentBlock
from core.models.intelligence_models import ArtifactRecord
from core.services.extraction.date_extraction_service import DateExtractionService
from core.services.extraction.document_extraction_service import DocumentExtractionService
from core.services.intelligence.deterministic_graph_analysis_service import (
    DeterministicGraphAnalysisService,
)
from core.services.intelligence.artifact_service import ArtifactService


def extract(text, block_type="paragraph", section_path=()):
    block = DocumentBlock("b1", "s1", 1, block_type, text, text,
                          section_path=list(section_path))
    return DateExtractionService().extract_dates([block], "s1")


@pytest.mark.parametrize("text", [
    "No. 21–1484", "Case No. 21-1484", "§ 1983", "42 U.S.C. 1983",
    "207 U. S. 1564", "1,999 voters participated.", "There were 1999 voters.",
    "ISBN 978-1-4028-9462-6", "Call 202-555-1999.", "Page 1999 contains it.",
    "The dataset has 2018 samples.", "The result was 2018 kg.",
    "On February 31, 2020 the announcement was made.",
])
def test_numbers_and_invalid_dates_do_not_become_date_observations(text):
    assert extract(text) == []


@pytest.mark.parametrize("text,role", [
    ("The result follows (Smith et al., 2018).", "citation"),
    ("See 207 U. S. 564, 576 (1908).", "citation"),
    ("See 139, 143 (1976).", "citation"),
    ("See (2023) 557.", "citation"),
    ("Copyright © 2018 Example Press.", "copyright"),
    ("The Civil Rights Act of 1967 applies.", "named_instrument"),
    ("Published in 2018 by Example Press.", "publication"),
])
def test_non_event_date_context_is_preserved_but_excluded(text, role):
    dates = extract(text)
    assert dates
    assert all(item.metadata["context_role"] == role for item in dates)
    assert all(item.metadata["timeline_eligible"] is False for item in dates)
    assert all(item.metadata["timeline_exclusion_reason"] for item in dates)


@pytest.mark.parametrize("text,year", [
    ("In 2018 the law changed (Smith, 2018).", "2018"),
    ("The work began in 1999.", "1999"),
    ("The 2002 result changed the field.", "2002"),
    ("The law was enacted in 1967.", "1967"),
    ("In the winter of 2018 the river froze.", "2018"),
])
def test_event_year_keeps_precision_and_is_not_lost_to_neighboring_citation(text, year):
    events = [d for d in extract(text) if d.metadata["timeline_eligible"]]
    assert len(events) == 1
    assert events[0].normalized_date == year
    assert events[0].metadata["precision"] == "year"


def test_date_context_survives_extraction_cache_round_trip():
    item = extract("In 2018 the law changed.")[0]
    restored = DocumentExtractionService._dict_to_date(
        DocumentExtractionService._date_to_dict(item))
    assert restored.metadata == item.metadata
    assert restored.location == item.location


@pytest.mark.parametrize("text,value,precision", [
    ("The meeting was held on 2020-01-15.", "2020-01-15", "day"),
    ("The meeting was held on January 15, 2020.", "2020-01-15", "day"),
    ("The work began in May 2020.", "2020-05", "month"),
])
def test_specific_dates_remain_single_calendar_valid_observations(text, value, precision):
    dates = extract(text)
    assert len(dates) == 1
    assert dates[0].normalized_date == value
    assert dates[0].metadata["precision"] == precision
    assert dates[0].metadata["timeline_eligible"]


def test_metadata_date_in_one_sentence_does_not_hide_event_in_next_sentence():
    dates = extract("Published in 1999. In 2018 the law changed.")
    assert [d.normalized_date for d in dates if d.metadata["timeline_eligible"]] == ["2018"]


def test_bibliography_section_does_not_enter_default_timeline():
    dates = extract("Smith, J. (2018). First work. Journal.",
                    section_path=["References"])
    assert dates and all(not d.metadata["timeline_eligible"] for d in dates)


class Project:
    def __init__(self):
        self._conn = sqlite3.connect(":memory:")
        self.db_intelligence = IntelligenceDB(self)
        self.db_intelligence.init_tables()

    def list_sources(self, include_removed=False):
        return [{"id": "s1", "path": "/synthetic/date.pdf", "source_type": "pdf"}]


def test_timeline_contains_only_date_observations_not_undated_argument_padding():
    project = Project()
    db = project.db_intelligence
    rows = [db.upsert_artifact(ArtifactRecord(
        artifact_id=identity, source_id="s1", artifact_type=kind,
        storage_ref_type="fixture", storage_ref_id=identity,
        exact_text=text, normalized_text=value, metadata=metadata,
    )) for identity, kind, text, value, metadata in [
        ("event", "date_mention", "In 2018 the law changed.", "2018",
         {"normalized_date": "2018", "context_role": "event", "timeline_eligible": True}),
        ("cite", "date_mention", "(Smith, 2018)", "2018",
         {"normalized_date": "2018", "context_role": "citation", "timeline_eligible": False}),
        ("unit", "argument_unit", "In 2018 the law changed.", "",
         {"class_label": "claim"}),
    ]]
    service = DeterministicGraphAnalysisService(project_manager=project)
    assert [row["artifact_id"] for row in service._timeline(
        [db.get_artifact(identity) for identity in rows])] == ["event"]


def test_legacy_timeline_dates_are_filtered_by_context_before_reprocessing():
    project = Project()
    rows = [dict(artifact_id="cite", artifact_type="date_mention", source_id="s1",
                 exact_text="See 207 U. S. 564 (1908).", normalized_text="1908",
                 metadata={"normalized_date": "1908", "exact_text": "1908"})]
    service = DeterministicGraphAnalysisService(project_manager=project)
    assert service._timeline(rows) == []


def test_date_context_and_exact_span_reach_persisted_artifacts_and_timeline():
    text = "In 2018 the law changed (Smith, 2018)."
    extracted = extract(text)

    class Dates:
        def get_dates(self, _source):
            return extracted

    project = Project()
    service = ArtifactService(project, Dates())
    service.sync_extraction_artifacts("s1", stages=["dates"])
    rows = project.db_intelligence.list_artifacts(source_id="s1", artifact_type="date_mention")
    assert len(rows) == 2
    for row in rows:
        loc = row["locator"]
        assert text[loc["char_start"]:loc["char_end"]] == row["metadata"]["exact_text"]
    projected = DeterministicGraphAnalysisService(project_manager=project)._timeline(rows)
    assert len(projected) == 1
    assert projected[0]["date"] == "2018"
    assert projected[0]["precision"] == "year"


def test_legacy_discovery_delegates_to_the_same_temporal_exclusions():
    from core.extraction.deterministic import _run_date_extractor

    text = "In 2018 the law changed (Smith, 2018).\nNo. 21–1484"
    groups = _run_date_extractor(text, [(0, text)])
    assert len(groups) == 1
    assert groups[0].extra_properties["date"] == "2018"
    assert len(groups[0].mentions) == 1


def _roles(text):
    import re
    from core.services.extraction.date_context import classify_date_context
    return [classify_date_context(text, m.start(), m.end()).role
            for m in re.finditer(r"1[0-9]{3}|20[0-2][0-9]", text)]


def test_bare_years_dated_by_syntax_without_a_temporal_noun():
    for text in ("in the 1647 will", "A Spanish source of 1548 commented", "around 1688);",
                 "dying between 1765 and 1768, only", "—cabildo of Ixil, 1767\n",
                 "Juan Cutz (d. 1762 Motul)", "the 1610 Tekax uprising", "from 1640 to 1835"):
        assert set(_roles(text)) == {"event"}, text


def test_quantity_shaped_years_stay_rejected():
    for text in ("a total of 1500 hectares", "There were 1500 houses.", "increased to 1765 tons",
                 "the 1500 participants"):
        assert "event" not in _roles(text), text


def test_decade_with_apostrophe_is_a_decade():
    from core.services.extraction.date_extraction_service import DateExtractionService
    from core.models.extraction_models import DocumentBlock
    text = "weapons given in the 1840’s civil wars"
    [found] = DateExtractionService().extract_dates([DocumentBlock("b", "d", 0, "paragraph", text, text)], "d")
    assert (found.normalized_date, found.metadata["precision"]) == ("1840", "decade")


def test_pin_cites_and_numbered_instruments_are_not_dates():
    for text in ("See infra , at 1701 - 1702. Furthermore", "(Ord. 2004-09, 10-4-2004)"):
        assert _roles(text)[0] == "non_date", text


def test_year_naming_an_instrument_or_in_its_citation_is_not_an_event():
    assert _roles("under the 1868 Treaty the Crow") == ["named_instrument"]
    from core.services.extraction.date_context import classify_date_context
    text = "(Ord. 2004-09, 10-4-2004)"
    assert classify_date_context(text, text.index("10-4"), len(text) - 1, tier="slash").role == "citation"
