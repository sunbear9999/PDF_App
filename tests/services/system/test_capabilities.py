"""The capability matrix: what works with which things installed."""
from dataclasses import replace

import pytest

pytest.importorskip("PySide6")

from core.engine.default_blueprints import DefaultBlueprints
from core.models.capability_models import INSTALLING, NOT_RUNNING, SWITCHED_OFF, WRONG_MODEL, CapabilitySpec
from core.registries import release_availability as release
from core.registries.intelligence_stage_registry import builtin_stage_specs
from core.registries.step_requirements import STEP_REQUIREMENTS
from tests import capability_helpers as setups
from tests.capability_helpers import capability_service

ALWAYS = {"search.words", "evidence.find"}
CHAT = {"ai.chat", "ai.brainstorm", "ai.search_terms", "ai.workspace_tools", "ai.selection_tools"}
MEANING = {"search.meaning", "methodology.meaning", "stage.embeddings", "stage.entity_embeddings"}
SMALL = {"source.ocr", "source.transcription"}
PROGRAMS = {"source.legacy_doc", "media.burn_captions", "reading.aloud"}
STAGES = {"stage." + spec.id for spec in builtin_stage_specs() if spec.enabled} - MEANING


@pytest.fixture(autouse=True)
def as_released(monkeypatch):
    monkeypatch.delenv(release.ENV, raising=False)


@pytest.mark.parametrize("facts, works", [
    (setups.NONE, set()),
    (setups.EMBEDDINGS_ONLY, MEANING),
    (setups.SMALL_ONLY, SMALL),
    (setups.CHAT_ONLY, CHAT),
    (setups.LLAMACPP, CHAT | MEANING),
    (setups.EVERYTHING, CHAT | MEANING | SMALL | PROGRAMS | {"ai.image_questions"}),
], ids=["nothing", "embeddings only", "small models only", "chat only", "llama.cpp", "everything"])
def test_matrix(facts, works):
    service = capability_service(facts)
    available = {spec.id for spec in service.registry.all() if service.available(spec.id)}
    assert available == works | ALWAYS | STAGES


def test_a_missing_chat_model_names_both_things_and_leads_to_the_first():
    state = capability_service().state("ai.chat")
    assert state.message == ("Chat needs Ollama (free, runs on this computer) and "
                             "a chat model such as Gemma 4 E2B (4.6 GB).")
    assert state.target == "backend:ollama"
    assert capability_service(setups.EMBEDDINGS_ONLY).state("ai.chat").target == "model:gemma4:e2b"


def test_embeddings_never_ask_for_a_chat_model():
    message = capability_service().state("search.meaning").message
    assert "embedding model" in message and "chat" not in message


def test_the_reasons_differ():
    def reason(name, **changes):
        return capability_service(replace(setups.EVERYTHING, **changes)).state(name).reason
    assert reason("ai.chat", running=False) == NOT_RUNNING
    assert reason("ai.chat", switched_off=True) == SWITCHED_OFF
    assert reason("ai.image_questions", models=(setups.TEXT_CHAT,)) == WRONG_MODEL
    busy = replace(setups.CHAT_ONLY, installing=frozenset({"model:ollama:nomic-embed-text"}))
    assert capability_service(busy).state("search.meaning").reason == INSTALLING
    assert capability_service(busy).state("ai.image_questions").reason != INSTALLING


def test_optional_models_never_switch_a_stage_off_but_are_named():
    state = capability_service().state("stage.entities")
    assert state.available and "GLiNER" in state.improvement_message
    assert state.improvement_target.startswith("dependency:")


def test_an_installed_model_that_is_off_in_this_project_is_still_only_an_improvement():
    facts = replace(setups.SMALL_ONLY, dependency_settings={"gliner_multi": "use_gliner"})
    names = [item.id for item in capability_service(facts).state("stage.entities").improvements]
    assert names == ["dependency:gliner_multi"]


def test_several_features_are_answered_in_one_sentence():
    state = capability_service().together(["stage.embeddings", "stage.entity_embeddings"], "This plan")
    assert state.message.count("Ollama") == 1


def test_release_switch(monkeypatch):
    service = capability_service(setups.EVERYTHING)
    assert service.state("ai.analysis").hidden and service.state("ai.research_agent").hidden
    assert all(service.state(f"ai.{name}").hidden for name in ("custom_tools", "blueprint_assistant", "bias_check"))
    monkeypatch.setenv(release.ENV, "analysis_mode=beta")
    assert service.available("ai.analysis") and not service.available("ai.research_agent")


def test_blueprints_need_what_their_steps_need():
    service = capability_service()
    assert not service.for_blueprint(DefaultBlueprints.get_reword_blueprint("x")).available
    assert capability_service(setups.CHAT_ONLY).for_blueprint(DefaultBlueprints.get_reword_blueprint("x")).available


def test_every_step_type_has_decided_what_it_needs():
    from core.registries.workflow_registry import build_default_blueprint_node_type_registry
    known = {node.step_type for node in build_default_blueprint_node_type_registry().all()}
    assert known, "the registry of step types is empty"
    assert known - set(STEP_REQUIREMENTS) == set()


def test_a_plugin_cannot_replace_a_feature_and_leaves_nothing_behind():
    service = capability_service()
    with pytest.raises(ValueError):
        service.registry.register(CapabilitySpec("ai.chat", "Mine", plugin_id="other"))
    service.registry.register(CapabilitySpec("other.tool", "My tool", ("chat_model",), plugin_id="other"))
    assert not service.available("other.tool")
    service.registry.remove_by_plugin("other")
    with pytest.raises(KeyError):
        service.state("other.tool")


def test_the_runner_refuses_before_it_starts_and_says_why():
    from types import SimpleNamespace
    from core.services.ai.workflow_runner_service import WorkflowNotReady, WorkflowRunnerService
    runner = SimpleNamespace(capability_service=capability_service())
    with pytest.raises(WorkflowNotReady, match="needs Ollama"):
        WorkflowRunnerService._require_ready(runner, DefaultBlueprints.get_reword_blueprint("x"))
