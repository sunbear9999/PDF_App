"""Golden round trip for the ontology v2 migration, written before the migration itself.

Old project -> one-time ``.pre-ontology-v2.bak`` -> single-transaction migration -> export the
board -> re-import into a fresh project. Roles, legacy fields, positions and collapsed state
must all survive, a second run must change nothing, and a failure must roll everything back.
"""
import dataclasses
import json
import os
import sqlite3

import pytest

from core.models.workspace_models import EdgeModel, NodeModel, WorkspaceModel
from core.project_manager import ProjectManager
from core.services.knowledge import ontology_migration_service as migration

VIEW = "1"
LEGACY_ENTITIES = {
    "claim": ("entity.claim", {"text": "Smart cities lower emissions", "confidence": 0.4}),
    "counter": ("entity.counterargument", {"text": "Rebound effects cancel savings", "target_claim_id": "claim",
                                           "severity": "high", "color": "#9c3d54"}),
    "assume": ("entity.reasoning", {"text": "Adoption is city-wide", "reasoning_role": "assumption", "confidence": 0.7}),
    "limit": ("entity.reasoning", {"text": "Only EU data", "reasoning_role": "limitation"}),
    "warrant": ("entity.reasoning", {"text": "Less driving means less CO2", "reasoning_role": "premise"}),
    "evidence": ("entity.evidence", {"text": "Emissions fell 12%", "exact_text": "Emissions fell 12%",
                                     "status": "refutes", "strength": 0.8, "pdf_path": "/papers/a.pdf"}),
    "plugin": ("entity.plugin_widget", {"text": "From a plugin", "widget_config": {"k": 1}}),
    "q1": ("entity.question", {"text": "Does it scale?"}),
    "q2": ("entity.question", {"text": "Which cities?"}),
}
LEGACY_RELATIONS = {
    "r_refutes": ("relation.refutes", "evidence", "claim", {"label": "Refutes", "color": "#d94848", "strength": 0.9}),
    "r_reasons": ("relation.reasons", "warrant", "claim", {"label": "My reason", "reasoning_note": "core step"}),
    "r_attr": ("relation.attributed_to", "evidence", "claim", {"context": "p. 4"}),
    "r_counter": ("relation.contradicts", "counter", "claim", {"label": "Contradicts"}),
    "r_follow": ("relation.follow_up", "q2", "q1", {"dependency": "must know cities first", "priority": "high"}),
    "r_follow_plain": ("relation.follow_up", "q1", "q2", {"dependency": ""}),
}
POSITIONS = {key: (index * 120.0, index * 45.5) for index, key in enumerate(LEGACY_ENTITIES)}


def _old_project(tmp_path, name="paper.pdfproj"):
    pm = ProjectManager()
    pm.create_project(str(tmp_path / name))
    conn = pm._conn
    conn.execute("INSERT OR REPLACE INTO views (id, view_type, name, properties) VALUES (?, 'view.graph', 'Board', '{}')", (VIEW,))
    for key, (entity_type, props) in LEGACY_ENTITIES.items():
        conn.execute("INSERT INTO entities (id, entity_type, origin_id, properties, state) VALUES (?, ?, NULL, ?, ?)",
                     (key, entity_type, json.dumps(props), json.dumps({"is_verified": True, "children_collapsed": key == "counter"})))
        x, y = POSITIONS[key]
        conn.execute("INSERT INTO view_entity_meta (view_id, entity_id, x, y, color, is_collapsed, properties) VALUES (?, ?, ?, ?, NULL, ?, ?)",
                     (VIEW, key, x, y, 1 if key == "counter" else 0, json.dumps({"width": 180, "height": 90})))
    for key, (relation_type, source, target, props) in LEGACY_RELATIONS.items():
        props = {**props, "view_ids": [VIEW]}
        conn.execute("INSERT INTO relations (id, relation_type, source_id, target_id, evidence_ids, properties, state) VALUES (?, ?, ?, ?, '[]', ?, '{}')",
                     (key, relation_type, source, target, json.dumps(props)))
    return pm


def _rows(pm, table, key_column="id"):
    cursor = pm._conn.execute(f"SELECT * FROM {table} ORDER BY {key_column}")
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _entity(pm, key):
    row = pm._conn.execute("SELECT entity_type, properties, state FROM entities WHERE id = ?", (key,)).fetchone()
    return row[0], json.loads(row[1]), json.loads(row[2])


def _relation(pm, key):
    row = pm._conn.execute("SELECT relation_type, source_id, target_id, properties FROM relations WHERE id = ?", (key,)).fetchone()
    return row[0], row[1], row[2], json.loads(row[3])


def _meta(pm):
    return {row[0]: (row[1], row[2], row[3]) for row in pm._conn.execute(
        "SELECT entity_id, x, y, is_collapsed FROM view_entity_meta WHERE view_id = ?", (VIEW,)).fetchall()}


def test_backup_then_single_transaction_migration_keeps_roles_positions_and_collapse(tmp_path):
    pm = _old_project(tmp_path)
    before_meta = _meta(pm)
    report = migration.migrate_project(pm, notify_user=False)
    backup = pm.project_filepath + migration.BACKUP_SUFFIX
    assert report["backup_path"] == backup and os.path.exists(backup)
    with sqlite3.connect(backup) as old:  # the backup file, never the live project file
        assert old.execute("SELECT entity_type FROM entities WHERE id='counter'").fetchone()[0] == "entity.counterargument"

    kind, props, state = _entity(pm, "counter")
    assert kind == "entity.claim" and props["argument_role"] == "counterargument" and props["stance"] == "con"
    assert props["legacy_properties"]["target_claim_id"] == "claim" and props["color"] == "#9c3d54"
    assert state["children_collapsed"] is True
    assert _entity(pm, "assume")[0] == "entity.assumption"
    assert _entity(pm, "assume")[1]["condition_text"] == "Adoption is city-wide"
    assert _entity(pm, "limit")[1]["argument_role"] == "limitation"
    kind, props, _ = _entity(pm, "warrant")
    assert kind == "entity.claim" and props["argument_role"] == "warrant"
    assert props["legacy_properties"]["reasoning_role"] == "premise"
    kind, props, _ = _entity(pm, "evidence")
    assert kind == "entity.quote" and props["evidence_role"] == "refutes" and props["is_verbatim"] is False
    assert props["strength"] == 0.8
    # Unknown (plugin) types are left exactly as they were: the plugin may simply not be loaded yet.
    assert _entity(pm, "plugin") == ("entity.plugin_widget", LEGACY_ENTITIES["plugin"][1], {"is_verified": True, "children_collapsed": False})

    kind, source, target, props = _relation(pm, "r_refutes")
    assert (kind, source, target) == ("relation.contradicts", "evidence", "claim")
    assert props["opposition_mode"] == "refutes" and props["label"] == "Contradicts" and props["strength"] == 0.9
    kind, _, _, props = _relation(pm, "r_reasons")
    assert kind == "relation.supports" and props["polarity_role"] == "warrant"
    assert props["label"] == "My reason" and props["description"] == "core step"
    kind, _, _, props = _relation(pm, "r_attr")
    assert kind == "relation.references" and props["relation_role"] == "attribution" and props["citation_context"] == "p. 4"
    kind, source, target, props = _relation(pm, "r_follow")
    assert (source, target) == ("q2", "q1") and props["relation_direction"] == "source_follows_target"
    assert props["legacy_properties"]["dependency"] == "must know cities first"
    assert "dependency" not in props or props["dependency"] == ""
    assert _meta(pm) == before_meta
    assert pm.get_metadata(migration.VERSION_KEY) == str(migration.ONTOLOGY_SCHEMA_VERSION)
    assert report["entities"] == 5 and report["relations"] == 5


def test_second_run_changes_nothing_and_makes_no_new_backup(tmp_path):
    pm = _old_project(tmp_path)
    migration.migrate_project(pm, notify_user=False)
    backup = pm.project_filepath + migration.BACKUP_SUFFIX
    stamp = os.path.getmtime(backup)
    entities, relations = _rows(pm, "entities"), _rows(pm, "relations")
    report = migration.migrate_project(pm, notify_user=False)
    assert report["already_current"] and report["entities"] == report["relations"] == 0
    assert _rows(pm, "entities") == entities and _rows(pm, "relations") == relations
    assert os.path.getmtime(backup) == stamp


def test_fresh_project_is_stamped_without_backup(tmp_path):
    pm = ProjectManager()
    pm.create_project(str(tmp_path / "fresh.pdfproj"))
    report = migration.migrate_project(pm, notify_user=False)
    assert report["backup_path"] is None and not os.path.exists(pm.project_filepath + migration.BACKUP_SUFFIX)
    assert pm.get_metadata(migration.VERSION_KEY) == str(migration.ONTOLOGY_SCHEMA_VERSION)


def test_failure_rolls_back_every_row_and_leaves_version_unset(tmp_path, monkeypatch):
    pm = _old_project(tmp_path)
    entities, relations = _rows(pm, "entities"), _rows(pm, "relations")
    calls = {"n": 0}
    real = migration.normalize_relation

    def explode(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("injected failure")
        return real(*args, **kwargs)
    monkeypatch.setattr(migration, "normalize_relation", explode)
    with pytest.raises(RuntimeError):
        migration.migrate_project(pm, notify_user=False)
    assert _rows(pm, "entities") == entities and _rows(pm, "relations") == relations
    assert pm.get_metadata(migration.VERSION_KEY) in (None, "")


def test_export_and_reimport_round_trip_keeps_roles_legacy_fields_positions_and_collapse(tmp_path):
    pm = _old_project(tmp_path)
    migration.migrate_project(pm, notify_user=False)
    exported = json.loads(json.dumps(dataclasses.asdict(pm.get_workspace_data(int(VIEW)))))

    fresh = ProjectManager()
    fresh.create_project(str(tmp_path / "copy.pdfproj"))
    migration.migrate_project(fresh, notify_user=False)
    board = WorkspaceModel(workspace_id=exported["workspace_id"],
                           nodes=[NodeModel(**node) for node in exported["nodes"]],
                           edges=[EdgeModel(**edge) for edge in exported["edges"]])
    fresh.sync_workspace(board)
    again = fresh.get_workspace_data(int(VIEW))
    nodes = {node.id: node for node in again.nodes}
    edges = {edge.id: edge for edge in again.edges}

    assert nodes["counter"].entity_properties["argument_role"] == "counterargument"
    assert nodes["counter"].entity_properties["legacy_properties"]["target_claim_id"] == "claim"
    assert nodes["evidence"].entity_properties["evidence_role"] == "refutes"
    assert nodes["warrant"].entity_properties["legacy_properties"]["reasoning_role"] == "premise"
    for key, (x, y) in POSITIONS.items():
        assert (nodes[key].x, nodes[key].y) == (x, y)
    assert nodes["counter"].entity_state["children_collapsed"] is True
    assert _meta(fresh)["counter"][2] == 1 and _meta(fresh)["claim"][2] == 0
    assert edges["r_refutes"].relation_type == "relation.contradicts"
    assert edges["r_refutes"].relation_properties["opposition_mode"] == "refutes"
    assert edges["r_follow"].relation_properties["legacy_properties"]["dependency"] == "must know cities first"
    assert nodes["plugin"].entity_type == "entity.plugin_widget"
    assert nodes["plugin"].entity_properties["widget_config"] == {"k": 1}
