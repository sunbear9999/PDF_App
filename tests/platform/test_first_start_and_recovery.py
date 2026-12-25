"""First start does not wait for the dictionary; an unreadable vector index is set aside, not fatal."""
import json
import sqlite3
from unittest.mock import MagicMock

import pytest

from core.dictionary_manager import DictionaryManager
from core.services.intelligence.vector_store_recovery import KEPT_SUFFIX, open_or_replace


def test_default_dictionary_is_installed_in_one_step(tmp_path):
    source = tmp_path / "words.json"
    source.write_text(json.dumps([{"word": "Co-op", "definition": "A shared business"}, {"word": "tribe", "definitions": ["a", "b"]}]))
    manager = DictionaryManager(str(tmp_path / "data"))
    assert manager.install_default(str(source), "Default English") == 2
    assert [d["name"] for d in manager.get_available_dictionaries()] == ["Default English"]
    assert manager.exact_search("coop")
    source.write_text("not json")
    with pytest.raises(ValueError):
        manager.install_default(str(source), "Broken")
    assert len(manager.get_available_dictionaries()) == 1


def test_old_entries_are_cleaned_once(tmp_path):
    DictionaryManager(str(tmp_path))._conn.close()
    db = sqlite3.connect(tmp_path / "papyrus_dictionaries.db")
    db.execute("PRAGMA user_version = 0")
    db.execute("INSERT INTO dictionaries (id, name, format) VALUES ('d', 'Old', 'json')")
    db.execute("INSERT INTO entries VALUES ('e', 'd', 'a.b', 'a.b', 'text')")
    db.commit()
    db.close()
    manager = DictionaryManager(str(tmp_path))
    assert manager._conn.execute("SELECT word FROM entries").fetchone() == ("ab",)
    assert manager._conn.execute("PRAGMA user_version").fetchone() == (1,)


class Panic(BaseException):
    pass


def test_unreadable_index_is_kept_and_replaced(tmp_path):
    folder = tmp_path / "p.pdfproj_chroma_db"
    folder.mkdir()
    (folder / "chroma.sqlite3").write_text("damaged")

    def opener(path):
        if (folder / "chroma.sqlite3").exists():
            raise Panic("range out of bounds")
        folder.mkdir(exist_ok=True)

    assert open_or_replace(str(folder), opener) is True
    kept = [p for p in tmp_path.iterdir() if KEPT_SUFFIX in p.name]
    assert len(kept) == 1 and (kept[0] / "chroma.sqlite3").read_text() == "damaged"


@pytest.mark.parametrize("error", [PermissionError("no"), RuntimeError("database is locked")])
def test_a_passing_problem_never_sets_the_index_aside(tmp_path, error):
    folder = tmp_path / "x_chroma_db"
    folder.mkdir()
    (folder / "f").write_text("good")
    with pytest.raises(type(error)):
        open_or_replace(str(folder), MagicMock(side_effect=error))
    assert (folder / "f").read_text() == "good"


def test_real_damaged_index_opens_empty(tmp_path):
    from core.llm_manager import LocalLLMManager
    project = str(tmp_path / "moved.pdfproj")
    manager = LocalLLMManager()
    assert manager.set_project_database(project) is False
    manager.collection.add(ids=["1"], documents=["text"], embeddings=[[0.1, 0.2]])
    manager.set_project_database("")
    (tmp_path / "moved.pdfproj_chroma_db" / "chroma.sqlite3").write_bytes(b"not a database" * 500)
    assert manager.set_project_database(project) is True
    assert manager.collection.count() == 0
    manager.set_project_database("")
