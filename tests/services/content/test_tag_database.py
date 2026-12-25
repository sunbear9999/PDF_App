import sqlite3

from core.project_manager import ProjectManager


def test_bulk_tag_assignment_and_uncapped_assignment_map(tmp_path):
    manager = ProjectManager()
    manager.create_project(str(tmp_path / "tags.pdfproj"))
    try:
        paths = [str(tmp_path / "a.pdf"), str(tmp_path / "b.pdf")]
        for path in paths:
            manager.add_source(path, "pdf")
        tag_id = manager.create_tag("Law", "#123456")
        assert manager.assign_tag_to_docs(paths + [paths[0]], tag_id) == 2
        assignments = manager.get_doc_tag_map()
        assert assignments == {
            path: [{
                "id": tag_id, "name": "Law", "color": "#123456",
                "parent_tag_id": None,
            }]
            for path in paths
        }
        assert manager.assign_tag_to_docs(paths, tag_id) == 0
    finally:
        if manager._conn:
            manager._conn.close()


def test_explicit_tag_parent_persists_and_cycles_are_rejected(tmp_path):
    manager = ProjectManager()
    manager.create_project(str(tmp_path / "hierarchy.pdfproj"))
    try:
        law = manager.create_tag("Law", "#111111")
        treaties = manager.create_tag("Treaties", "#222222")
        manager.set_tag_parent(treaties, law)
        by_id = {tag["id"]: tag for tag in manager.get_all_tags()}
        assert by_id[treaties]["parent_tag_id"] == law
        try:
            manager.set_tag_parent(law, treaties)
        except ValueError as exc:
            assert "cycle" in str(exc).lower()
        else:
            raise AssertionError("tag hierarchy cycles must be rejected")
        assert {tag["id"]: tag["parent_tag_id"] for tag in manager.get_all_tags()} == {
            law: None, treaties: law,
        }
    finally:
        if manager._conn:
            manager._conn.close()


def test_existing_project_adds_parent_tag_column_without_losing_tags(tmp_path):
    path = str(tmp_path / "old-tags.pdfproj")
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT UNIQUE, color TEXT)")
    connection.execute("INSERT INTO tags VALUES (1, 'Law', '#123456')")
    connection.commit()
    connection.close()
    manager = ProjectManager()
    manager.project_filepath = path
    manager.db_schema.init_database()
    try:
        columns = {row[1] for row in manager._conn.execute("PRAGMA table_info(tags)")}
        assert "parent_tag_id" in columns
        assert manager.get_all_tags() == [{
            "id": 1, "name": "Law", "color": "#123456", "parent_tag_id": None,
        }]
    finally:
        manager._conn.close()
