"""Questions recorded with the example show whether another computer's embedding model fits its index."""
import pytest

from core.backends.embedding_errors import EmbeddingServerUnavailable
from core.services.example_project import questions, working_copy
from core.services.example_project.bundle import ExampleError, read_bundle, read_json, write_json
from example_project_helpers import make_bundle


@pytest.fixture
def example(tmp_path):
    bundle = read_bundle(make_bundle(tmp_path))
    write_json(bundle.folder / questions.QUESTIONS, {"questions": [{"text": "Do trees cool?"}]})
    return bundle, working_copy.make_copy(bundle, tmp_path / "copy")


def _model(value):
    asked = []

    def embed(text):
        asked.append(text)
        return [value] * dimensions
    embed.asked = asked
    return embed


dimensions = 3


@pytest.fixture(autouse=True)
def _dimensions(example):
    global dimensions
    dimensions = example[0].manifest["embedding"]["dimensions"]


def test_the_same_model_agrees_and_another_does_not(example):
    model = _model(0.1)
    assert "recorded" in questions.ask(*example, model, record=True)
    assert model.asked == ["search_query: do trees cool?"]                  # as the program asks it
    assert read_json(example[0].folder / questions.QUESTIONS)["questions"][0]["found"]
    assert "100%" in questions.ask(*example, _model(0.1005))
    with pytest.raises(ExampleError, match="other passages.*Do trees cool"):
        questions.ask(*example, _model(5.0))


def test_nothing_recorded_or_no_model_is_a_failure_and_not_a_pass(example):
    with pytest.raises(ExampleError, match="other passages"):
        questions.ask(*example, _model(0.1))

    def silent(_text):
        raise EmbeddingServerUnavailable("no answer")
    with pytest.raises(ExampleError, match="could not be asked"):
        questions.ask(*example, silent)
    (example[0].folder / questions.QUESTIONS).unlink()
    with pytest.raises(ExampleError, match="cannot be read"):
        questions.ask(*example, _model(0.1))
