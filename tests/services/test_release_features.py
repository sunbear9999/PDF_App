"""What this version hides or marks as a beta, and what an imported pack may not bring."""
import json
import zipfile
from types import SimpleNamespace

import pytest

from core.engine.default_blueprints import DefaultBlueprints
from core.registries import release_availability as release
from core.services.packs.pack_service import PackService
from core.services.packs.script_guard import carries_code

HIDDEN = {release.RESEARCH_AGENT, release.ANALYSIS_MODE, release.WEB_COMPANION, release.BIAS_LAB, release.BLUEPRINT_TOOLS}
BETA = {release.BOARD_AI, release.METHODS_GUIDANCE, release.CHART_DATA}
SCRIPT = {"step_id": "run", "step_type": "PYTHON_SCRIPT", "inputs": {"script": "result = 1"}}
QUERY = {"step_id": "ask", "step_type": "LLM_QUERY", "inputs": {"query": "{user_input}"}}


@pytest.fixture(autouse=True)
def as_released(monkeypatch):
    monkeypatch.delenv(release.ENV, raising=False)


def _branch(logic, *steps):
    return {"step_id": "if", "step_type": "BRANCH", "inputs": {"logic": logic}, "if_true": list(steps), "if_false": []}


def test_the_release_settings():
    assert {name for name in release.RELEASE if not release.is_available(name)} == HIDDEN
    assert {name for name in release.RELEASE if release.is_beta(name)} == BETA
    assert release.label(release.BOARD_AI, "AI") == "AI (Beta)"
    assert release.label(release.BIAS_LAB, "Bias Lab") == "Bias Lab"
    assert set(release.BLUEPRINT_FEATURES.values()) <= HIDDEN


def test_extract_claims_is_offered_only_with_the_blueprint_tools(monkeypatch):
    from core.papyrus_core import PapyrusCore
    added = []
    core = SimpleNamespace(plugin_extension_registry=SimpleNamespace(add_dock_action=added.append))
    PapyrusCore._register_builtin_dock_actions(core)
    assert added == []
    monkeypatch.setenv(release.ENV, "blueprint_tools=on")
    PapyrusCore._register_builtin_dock_actions(core)
    assert [spec.action_id for spec in added] == ["core.extract_claims"]


@pytest.mark.parametrize("data", [
    SCRIPT, {**SCRIPT, "step_type": " python_script "}, {"type_id": "workflow.python_script"},
    {"steps": [QUERY, _branch("state.get('a') == 1", SCRIPT)]},
    _branch("__import__('os').system('x')"), _branch("state.get('a').__class__"), _branch("state.get('a') == '{b}'"),
    _branch("[x for x in state]"), _branch("state.pop('a')"), _branch("(lambda: 1)()"), _branch("not valid python"),
])
def test_program_code_is_recognised(data):
    assert carries_code(data)


@pytest.mark.parametrize("logic", ["", "state.get('use', False) == True", "state['n'] > 3 and not state.get('x')"])
def test_plain_conditions_are_allowed(logic):
    assert not carries_code({"steps": [_branch(logic, QUERY)]})


def test_the_conditions_of_the_built_in_chat_are_allowed():
    import dataclasses
    from core.engine.blueprints.methodology_brainstorm import get_methodology_brainstorm_blueprint
    for blueprint in (DefaultBlueprints.get_brainstorm_blueprint(None, "Brainstorm System - Default"), get_methodology_brainstorm_blueprint(None)):
        assert not carries_code(dataclasses.asdict(blueprint))


def test_an_import_leaves_out_what_contains_code(tmp_path):
    entries = {
        "blueprints/good.json": {"_pack_id": "Good", "name": "Good", "steps": [QUERY]},
        "blueprints/bad.json": {"_pack_id": "Bad", "name": "Bad", "steps": [_branch("True", SCRIPT)]},
        "steps/steps.json": {"ask": QUERY, "run": SCRIPT},
        "manifest.json": {"pack_id": "p", "name": "P", "ppack_version": "1.0", "app_version": "", "created_at": "",
                          "description": "", "categories": {"blueprints": ["Good", "Bad"], "steps": ["ask", "run"]},
                          "dependencies": {}},
    }
    pack = tmp_path / "p.ppack"
    with zipfile.ZipFile(pack, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, json.dumps(data))
    blueprints = SimpleNamespace(blueprints={}, blueprint_file=str(tmp_path / "b.json"), save=lambda *a: None)
    steps = SimpleNamespace(library={}, save_library=lambda: None)
    service = PackService(blueprint_manager=blueprints, step_manager=steps)
    summary = service.import_pack(str(pack), {"blueprints": [], "steps": []})
    assert summary == {"blueprints": 1, "steps": 1}
    assert list(blueprints.blueprints) == ["Good"] and list(steps.library) == ["ask"]
    assert sorted(service.left_out) == ["Bad", "run"]


def test_only_zotero_is_built_into_the_program():
    from core.plugins.plugin_folders import BUNDLED
    assert BUNDLED == ("zotero",)
    spec = open("main.spec", encoding="utf-8").read()
    assert "in BUNDLED" in spec and "os.walk('plugins')" not in spec
