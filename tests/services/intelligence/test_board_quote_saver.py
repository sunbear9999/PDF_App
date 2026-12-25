"""Accepted quotes become real highlights carrying the assistant's note."""
import json

import pytest

from core.models.intelligence_models import ArtifactRecord
from core.services.knowledge.board_quote_saver import BoardQuoteSaver
from tests.services.intelligence.test_reference_notes import service  # noqa: F401  (fixture)

WORDS = "the city adopted ranked choice voting."


def quote(identity="ai:1", text=WORDS, note="Shows the date", **source):
    return {"id": identity, "text": text, "note": note, "suggested_note": "Shows the date",
            "source": {"source_id": "s", "doc_name": "paper.pdf", "page": 0, **source}}


def test_new_quote_is_highlighted_with_the_suggested_note(service):  # noqa: F811
    result = BoardQuoteSaver(service).save_quotes([quote(artifact_id="passage")], "trace")["ai:1"]
    row = result["highlight"]
    assert not result["existing"] and row["text_content"] == WORDS and row["note_content"] == "Shows the date"
    assert json.loads(row["rect_coords"])["reference_anchor"]["spans"][0]["rects"]
    note = next(r for r in service.db.list_artifacts(source_id="s", artifact_type="note"))
    assert note["metadata"]["authored_by"] == "model" and note["metadata"]["assistant_lineage"]["trace_id"] == "trace"


def test_note_the_user_rewrote_is_recorded_as_theirs(service):  # noqa: F811
    BoardQuoteSaver(service).save_quotes([quote(note="My own words")])
    note = next(r for r in service.db.list_artifacts(source_id="s", artifact_type="note"))
    assert note["exact_text"] == "My own words" and note["metadata"]["authored_by"] == "user"


@pytest.mark.parametrize("artifact", [None, "missing", "wide"])
def test_search_passage_without_its_own_position_uses_the_sentence_that_holds_the_quote(service, artifact):  # noqa: F811
    path = service.project_manager.list_sources()[0]["path"]
    service.db.upsert_artifact(ArtifactRecord(
        artifact_id="wide", source_id="s", source_path=path, source_type="pdf", artifact_type="chunk",
        exact_text=f"Heading\nIn 2018 {WORDS}\nMore", locator={"page": 0, "source_spans": [
            {"block_id": "x", "page": 0, "char_start": 0, "char_end": 3}, {"block_id": "y", "page": 0, "char_start": 0, "char_end": 3}]}))
    result = BoardQuoteSaver(service).save_quotes([quote(artifact_id=artifact)])["ai:1"]
    assert result.get("highlight"), result


def test_same_words_reuse_the_highlight_and_keep_its_note(service):  # noqa: F811
    saver = BoardQuoteSaver(service)
    first = saver.save_quotes([quote()])["ai:1"]["highlight"]
    second = saver.save_quotes([quote("ai:2", note="Another note")])["ai:2"]
    assert second["existing"] and second["highlight"]["id"] == first["id"]
    assert second["highlight"]["note_content"] == "Shows the date" and len(service.project_manager.get_highlights()) == 1


def test_quote_without_a_place_gives_a_reason_and_does_not_stop_the_others(service):  # noqa: F811
    results = BoardQuoteSaver(service).save_quotes([quote("ai:1", "words that are not in this paper"), quote("ai:2")])
    assert results["ai:1"]["reason"] and results["ai:2"]["highlight"]
