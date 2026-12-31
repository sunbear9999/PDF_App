"""Only cards an AI or embedding tool suggested start unverified; older projects are repaired once."""
import json

import pytest

from core.db import card_verification_repair
from core.models.workspace_models import NodeModel, WorkspaceModel
from core.project_manager import ProjectManager
from core.services.intelligence.reference_note_lineage import resolve_lineage, suggested_by
from core.services.intelligence.reference_note_records import ids


def card(identity, **values):
    return NodeModel(id=identity, quote="", note="text", color="#333333", is_custom=True, x=0, y=0, width=150, height=80, **values)


@pytest.fixture
def pm(tmp_path):
    manager = ProjectManager()
    manager.create_project(str(tmp_path / "board.pdfproj"))
    yield manager
    manager._conn.close()


def states(pm):
    return {node.id: (node.is_verified, node.entity_state["is_verified"], node.entity_state.get("ai_generated"))
            for node in pm.get_workspace_data(1).nodes}


def test_defaults_follow_who_made_the_card_and_survive_a_save(pm):
    pm.sync_workspace(WorkspaceModel(1, nodes=[
        card("mine"), card("ai", node_origin="ai"),
        card("found", entity_state={"is_verified": False, "ai_generated": False, "origin": "find_evidence"})]))
    assert states(pm) == {"mine": (1, True, False), "ai": (0, False, True), "found": (0, False, False)}
    pm.set_node_verification("found", True)
    assert states(pm)["found"] == (1, True, False)


def test_only_suggested_notes_are_traced_back_to_a_tool():
    class Store:
        rows = {}

        def get_artifact(self, identity):
            return self.rows.get(identity)

    class Project:
        db_intelligence = Store()

    for name, origin in (("user", None), ("retrieval", {"kind": "retrieval"}),
                         ("assistant", {"kind": "assistant", "suggested_text": "before the user edited it"})):
        _producer, metadata = resolve_lineage(Project(), origin, "body")
        Store.rows[ids("s", name)["note_id"]] = {"metadata": metadata}
    found = {name: suggested_by(Project(), "s", f"LinkedNote|{name}") for name in ("user", "retrieval", "assistant", "missing")}
    assert found == {"user": "", "retrieval": "retrieval", "assistant": "assistant", "missing": ""}


def test_old_projects_are_repaired_once(pm):
    conn = pm._conn
    human = {"is_verified": False, "ai_generated": False, "origin": "human"}
    made_by_ai = {"is_verified": False, "ai_generated": True, "origin": "ai"}
    conn.execute("INSERT INTO sources (id, path, source_type) VALUES ('src', '/p/a.pdf', 'pdf')")
    rows = [("LinkedNote|mine", "entity.quote", None, human), ("LinkedNote|chat", "entity.quote", None, human),
            ("idea", "entity.claim", None, made_by_ai), ("doc", "entity.source", "/p/a.pdf", made_by_ai)]
    for identity, kind, origin_id, state in rows:
        conn.execute("INSERT INTO entities (id, entity_type, origin_id, properties, state) VALUES (?, ?, ?, '{}', ?)",
                     (identity, kind, origin_id, json.dumps(state)))
        conn.execute("INSERT INTO view_entity_meta (view_id, entity_id, x, y, is_collapsed, properties) VALUES ('1', ?, 0, 0, 0, '{}')",
                     (identity,))
    conn.execute("INSERT INTO entities (id, entity_type, properties, state) VALUES ('off_board', 'entity.date', '{}', ?)",
                 (json.dumps(human),))
    conn.execute("INSERT INTO intelligence_artifacts (artifact_id, artifact_type, storage_ref_type, storage_ref_id, metadata_json, "
                 "created_at, updated_at) VALUES ('n', 'note', 'highlight_notes', 'LinkedNote|chat', ?, '', '')",
                 (json.dumps({"authored_by": "user", "assistant_lineage": {"trace_id": "t"}}),))
    conn.execute("DELETE FROM metadata WHERE key=?", (card_verification_repair.FLAG,))
    card_verification_repair.repair(conn.cursor())
    assert states(pm) == {"LinkedNote|mine": (1, True, False), "LinkedNote|chat": (0, False, True),
                          "idea": (0, False, True), "doc": (1, True, False)}
    assert json.loads(conn.execute("SELECT state FROM entities WHERE id='off_board'").fetchone()[0]) == human

    conn.execute("UPDATE entities SET state=? WHERE id='LinkedNote|mine'", (json.dumps(human),))
    card_verification_repair.repair(conn.cursor())          # the flag is set: later choices are left alone
    assert states(pm)["LinkedNote|mine"][0] == 0
