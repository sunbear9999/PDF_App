"""Sort orders, type filters and facet counts for Intelligence lists, across cursor pages."""
import sqlite3
from dataclasses import replace
from types import SimpleNamespace

import pytest

from core.db.intelligence_artifact_queries import ORDERINGS
from core.db.intelligence_db import IntelligenceDB
from core.models.entity_categories import MEASURE_TYPES
from core.models.intelligence_models import ArtifactQuery, ArtifactRecord
from core.services.intelligence.artifact_browsing import validate_preferences

NAMES = [("Maya", "NORP", 40), ("Ixil", "LOCATION", 12), ("Roys", "PERSON", 30), ("1700", "DATE", 50),
         ("zeta", "CONCEPT", 3), ("Älvsborg", "LOCATION", 7), ("12 ms", "METRIC", 9), ("Pech", "NORP", 12)]


@pytest.fixture
def db():
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False))
    database = IntelligenceDB(pm)
    database.init_tables()
    records = []
    for index, (name, kind, count) in enumerate(NAMES):
        records.append(ArtifactRecord(artifact_id=f"e{index}", artifact_type="entity", exact_text=name,
                                      metadata={"entity_type": kind, "mention_count": count}))
        records.append(ArtifactRecord(artifact_id=f"m{index}", source_id="a", artifact_type="entity_mention",
                                      parent_artifact_id=f"e{index}", exact_text=name, metadata={"entity_type": kind}))
    database.upsert_artifacts(records)
    return database


def _all(db, query):
    names, cursor = [], ""
    while True:
        page = db.query_entities(replace(query, cursor=cursor))
        assert not page.get("invalidated"), page.get("reason")
        names.extend(row["exact_text"] for row in page["items"])
        cursor = page["next_cursor"]
        if not cursor:
            return names


@pytest.mark.parametrize("order", sorted(ORDERINGS))
def test_every_order_pages_through_all_rows_once(db, order):
    if order == "date":
        pytest.skip("date order is for dated rows")
    names = _all(db, ArtifactQuery(order_by=order, limit=3))
    assert sorted(names) == sorted(name for name, _, _ in NAMES)


def test_mention_orders_use_counts_and_ties_stay_stable_across_pages(db):
    most = _all(db, ArtifactQuery(order_by="mentions_desc", limit=2))
    assert most[:3] == ["1700", "Maya", "Roys"]
    assert set(most[3:5]) == {"Ixil", "Pech"}          # equal counts split over a page boundary
    least = _all(db, ArtifactQuery(order_by="mentions_asc", limit=2))
    assert least == list(reversed(most))


def test_alphabetical_order_ignores_case_and_keeps_non_ascii(db):
    names = _all(db, ArtifactQuery(order_by="alpha", limit=3))
    assert names.index("Ixil") < names.index("Maya") < names.index("zeta")
    assert "Älvsborg" in names
    assert _all(db, ArtifactQuery(order_by="alpha_desc", limit=3)) == list(reversed(names))


def test_unknown_order_is_refused(db):
    with pytest.raises(ValueError, match="order_by"):
        db.query_entities(ArtifactQuery(order_by="bogus"))


def test_measures_are_excluded_and_type_filter_selects(db):
    names = _all(db, ArtifactQuery(order_by="mentions_desc", exclude_entity_types=sorted(MEASURE_TYPES)))
    assert "1700" not in names and "12 ms" not in names and names[0] == "Maya"
    assert _all(db, ArtifactQuery(entity_types=["NORP"], order_by="alpha")) == ["Maya", "Pech"]


def test_facets_count_each_value_ignoring_their_own_filter(db):
    query = ArtifactQuery(entity_types=["NORP"])
    counts = db.facet_counts(query, "entity_type", entities=True)
    assert counts["LOCATION"] == 2 and counts["NORP"] == 2 and counts["DATE"] == 1
    narrowed = db.facet_counts(replace(query, text="Maya"), "entity_type", entities=True)
    assert narrowed == {"NORP": 1}
    kinds = db.facet_counts(ArtifactQuery(), "artifact_type")
    assert kinds == {"entity": len(NAMES), "entity_mention": len(NAMES)}


def test_entity_rows_keep_project_count_next_to_scoped_count(db):
    row = db.query_entities(ArtifactQuery(text="Maya"))["items"][0]
    assert row["metadata"]["mention_count"] == 1 and row["metadata"]["project_mention_count"] == 40


def test_saved_filter_preferences_are_validated():
    state = validate_preferences({"views": {"entities": {"filters": {
        "sort": "mentions_desc", "menus": {"entity_type": {"selected": ["PERSON", 3], "hide_measures": 1}},
        "evil": "x"}}}})
    assert state["views"]["entities"]["filters"] == {
        "sort": "mentions_desc", "menus": {"entity_type": {"selected": ["PERSON"], "hide_measures": True, "require_all": False}}}
    assert "filters" not in validate_preferences({"views": {"x": {"filters": "nope"}}})["views"]["x"]


def _tagged_project(db):
    conn = db._conn
    conn.execute("CREATE TABLE IF NOT EXISTS sources (id TEXT PRIMARY KEY, path TEXT UNIQUE)")
    conn.execute("CREATE TABLE IF NOT EXISTS tags (id INTEGER PRIMARY KEY, name TEXT UNIQUE, color TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS doc_tags (doc_id TEXT, tag_id INTEGER)")
    conn.executemany("INSERT INTO sources VALUES (?,?)", [("a", "/a.pdf"), ("b", "/b.pdf")])
    conn.execute("INSERT INTO tags VALUES (1,'Law','#fff')")
    conn.execute("INSERT INTO doc_tags VALUES ('/b.pdf', 1)")
    db.upsert_artifacts([
        ArtifactRecord(artifact_id="sx", source_id="a", artifact_type="sentence", exact_text="Treaty text",
                       metadata={"tags": ["key", "treaty"]}),
        ArtifactRecord(artifact_id="sy", source_id="b", artifact_type="sentence", exact_text="Treaty ruling",
                       metadata={"tags": ["key"]}),
        ArtifactRecord(artifact_id="mb", source_id="b", artifact_type="entity_mention", parent_artifact_id="e2",
                       exact_text="Roys")])


def test_record_tags_narrow_with_any_or_all_and_combine_with_search(db):
    _tagged_project(db)
    base = ArtifactQuery(artifact_types=["sentence"])
    ids = lambda q: sorted(r["artifact_id"] for r in db.query_artifacts(q)["items"])
    assert ids(replace(base, tag_filters=["key", "treaty"], tag_logic="OR")) == ["sx", "sy"]
    assert ids(replace(base, tag_filters=["key", "treaty"], tag_logic="AND")) == ["sx"]
    assert ids(replace(base, tag_filters=["key"], tag_logic="OR", text="ruling")) == ["sy"]
    assert db.facet_counts(base, "tag") == {"key": 2, "treaty": 1}


def test_document_tags_filter_records_and_entities_by_their_sources(db):
    _tagged_project(db)
    assert [r["artifact_id"] for r in db.query_artifacts(ArtifactQuery(artifact_types=["sentence"], source_tags=["Law"]))["items"]] == ["sy"]
    entities = db.query_entities(ArtifactQuery(source_tags=["Law"]))["items"]
    assert [r["exact_text"] for r in entities] == ["Roys"]           # mentioned in a Law document
    assert db.facet_counts(ArtifactQuery(), "source_tag", entities=True) == {"Law": 1}
