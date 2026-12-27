"""A tiny example project, made for tests only. It never ships."""
import json
import os

import fitz

from core.models.ontology_model import EntityModel, RelationModel
from core.project_manager import ProjectManager
from core.services.example_project import builder
from core.services.example_project.bundle import NOTICE, SOURCES

MODEL = "nomic-embed-text"
TITLE = "Tiny example"


def close(manager):
    with manager.db_lock:
        manager._conn.close()
        manager._conn = None


def make_project(folder, *, model=MODEL, documents=("First paper.pdf", "Zweite Quelle ü.pdf")):
    """A project with documents outside it, board cards, a link, a highlight, results, an index and private data."""
    folder.mkdir(parents=True, exist_ok=True)
    manager = ProjectManager()
    project = folder / f"{TITLE}.pdfproj"
    assert manager.create_project(str(project)), manager.last_error
    for name in documents:
        path = folder / "documents" / name
        path.parent.mkdir(exist_ok=True)
        with fitz.open() as doc:
            doc.new_page().insert_text((72, 72), f"Text of {name}")
            doc.save(str(path))
        manager.add_pdf(str(path))
    first = manager.list_sources()[0]
    _fill(manager, first, model)
    close(manager)
    _index(f"{project}_chroma_db", first, model)
    return project


def _fill(manager, source, model):
    graph = manager.db_graph
    graph.upsert_entity(EntityModel("card-claim", "entity.claim", properties={"text": "A claim"}))
    graph.upsert_entity(EntityModel("card-evidence", "entity.evidence", properties={"text": "Some evidence"}))
    graph.upsert_relation(RelationModel("link-1", "card-evidence", "card-claim", "relation.supports"))
    run = manager._conn.execute
    for card in ("card-claim", "card-evidence"):
        run("INSERT INTO view_entity_meta (view_id, entity_id, x, y) VALUES ('1', ?, 0, 0)", (card,))
    run("INSERT INTO highlights (id, doc_id, page_num, rect_coords, text_content) VALUES ('high-1', ?, 0, '[]', 'Text')",
        (source["path"],))
    for identity, kind, text in (("passage-1", "sentence", "Text of the first paper"), ("person-1", "entity", "Ada")):
        run("INSERT INTO intelligence_artifacts (artifact_id, source_id, source_path, artifact_type, exact_text) "
            "VALUES (?, ?, ?, ?, ?)", (identity, source["id"], source["path"], kind, text))
    run("INSERT INTO intelligence_artifact_embeddings (artifact_id, source_id, status, model_name) "
        "VALUES ('passage-1', ?, 'complete', ?)", (source["id"], model))
    run("INSERT INTO chat_messages (tab_name, role, content) VALUES ('chat', 'user', 'private words')")
    run("INSERT INTO ai_audit_log (prompt, response) VALUES ('private words', 'x')")
    manager.set_metadata("active_rag_docs", json.dumps([source["path"]]))
    manager.set_metadata("ontology_schema_version", "2")
    manager.set_metadata("project_folder", os.path.dirname(source["path"]))


def _index(folder, source, model):
    import chromadb
    from chromadb.config import Settings
    client = chromadb.PersistentClient(path=folder, settings=Settings(anonymized_telemetry=False))
    client.get_or_create_collection("pdf_workspace").upsert(
        ids=["passage-1"], documents=["Text of the first paper"], embeddings=[[0.1] * 8],
        metadatas=[{"source_id": source["id"], "doc_id": source["path"], "model_name": model, "artifact_id": "passage-1"}])


OBJECTS = {"main-claim": {"kind": "card", "id": "card-claim", "label": "the main claim"},
           "first-link": {"kind": "link", "id": "link-1"}, "first-note": {"kind": "highlight", "id": "high-1"},
           "a-person": {"kind": "entity", "id": "person-1"}, "a-passage": {"kind": "extracted", "id": "passage-1"}}


def make_bundle(tmp_path, **options):
    """A built and filled-in example. Returns its folder."""
    folder = tmp_path / "bundle"
    project = make_project(tmp_path / "author", **options)
    builder.init(folder)
    _edit(folder / "manifest.json", title=TITLE, summary="For tests")
    (folder / "objects.json").write_text(json.dumps(OBJECTS), encoding="utf-8")
    builder.build(project, folder)
    sources = json.loads((folder / SOURCES).read_text(encoding="utf-8"))
    for entry in sources["documents"]:
        entry.update({key: "Made for a test" for key in builder.SOURCE_FIELDS}, may_be_redistributed=True)
    (folder / SOURCES).write_text(json.dumps(sources), encoding="utf-8")
    (folder / NOTICE).write_text("Made for a test", encoding="utf-8")
    return folder


def _edit(path, **values):
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**data, **values}), encoding="utf-8")


edit_json = _edit
