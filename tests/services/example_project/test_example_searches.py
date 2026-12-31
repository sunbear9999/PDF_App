"""The searches recorded with the bundled index show that another system finds the same passages."""
import chromadb
import pytest
from chromadb.config import Settings

from core.services.example_project import vector_index


@pytest.fixture
def index(tmp_path):
    client = chromadb.PersistentClient(path=str(tmp_path / "index"), settings=Settings(anonymized_telemetry=False))
    rows = client.get_or_create_collection("pdf_workspace", metadata={"hnsw:space": "cosine"})
    rows.add(ids=[f"p{number:02}" for number in range(40)],
             embeddings=[[1.0, number / 10, (number % 7) / 7] for number in range(40)], documents=["text"] * 40)
    client.get_or_create_collection("smaller").add(ids=["x"], embeddings=[[1.0, 0.0]], documents=["text"])
    client.clear_system_cache()
    return tmp_path / "index"


def test_searches_are_spread_over_the_largest_collection_and_repeat(index):
    recorded = vector_index.searches(index)
    assert len(recorded) == vector_index.PROBES and {probe["collection"] for probe in recorded} == {"pdf_workspace"}
    assert all(probe["distances"][0] == 0 and len(probe["distances"]) == vector_index.NEAREST for probe in recorded)
    assert vector_index.agreement(index, recorded) == 1.0


def test_other_results_and_missing_passages_lower_the_agreement(index):
    recorded = vector_index.searches(index)
    other = [{**probe, "distances": [9.0] * 5} for probe in recorded]
    assert vector_index.agreement(index, other) == 0.0
    gone = [{**probe, "id": "not there"} for probe in recorded]
    assert vector_index.agreement(index, gone) == 0.0


def test_a_bundle_without_recorded_searches_still_passes(index):
    assert vector_index.agreement(index, []) == 1.0


def test_validate_names_an_index_that_searches_differently(tmp_path):
    import json
    from core.services.example_project import validator
    from example_project_helpers import edit_json, make_bundle
    folder = make_bundle(tmp_path)
    assert any("recorded searches give 100%" in fact for fact in validator.validate(folder).facts)
    embedding = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["embedding"]
    embedding["searches"][0]["distances"] = [9.0]
    edit_json(folder / "manifest.json", embedding=embedding)
    assert any("other results" in problem for problem in validator.validate(folder).problems)
