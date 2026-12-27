"""What a plugin may teach: pages, walkthroughs, conditions, targets and requirements of its own."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QPushButton

from core.help.help_registry import HelpRegistry
from core.help.tutorial_registry import TutorialRegistry
from core.help.ui_target_registry import UITargetRegistry
from core.help.walkthrough_registry import WalkthroughRegistry
from core.models.capability_models import CapabilitySpec
from core.plugins.learning_api import LearningApiMixin
from core.plugins.papyrus_api import PapyrusAPI
from tests import capability_helpers as setups

APP = QApplication.instance() or QApplication([])
PAGE = {"title": "T", "summary": "S", "body": "B", "category": "Plugins"}


class Api(LearningApiMixin):
    def __init__(self, core, plugin_id):
        self._core, self._plugin_id = core, plugin_id


@pytest.fixture
def core():
    capabilities, tutorials = setups.capability_service(setups.NONE), TutorialRegistry()
    walkthroughs = WalkthroughRegistry(tutorials)
    walkthroughs.capability_known = lambda name: capabilities.registry.get(name) is not None
    return SimpleNamespace(
        capability_service=capabilities, capability_registry=capabilities.registry,
        help_service=SimpleNamespace(help_registry=HelpRegistry(), tutorial_registry=tutorials,
                                     walkthroughs=walkthroughs, ui_target_registry=UITargetRegistry()))


@pytest.fixture
def api(core):
    return Api(core, "plug")


def _tour(name="plug.tour", **changes) -> dict:
    return {"id": name, "title": "Tour", "steps": [{"id": "a", "title": "A", "text": "x"}], **changes}


def test_the_real_api_has_these_functions():
    assert issubclass(PapyrusAPI, LearningApiMixin)


def test_everything_a_plugin_added_goes_with_it(core, api):
    other, button = Api(core, "plugged"), QPushButton("Go")          # an id that begins the same
    for each in (api, other):
        name = each._plugin_id
        each.register_help_topic({"id": f"{name}.page", **PAGE})
        each.register_walkthrough_condition(f"{name}.ready", lambda: True)
        each.register_ui_target(f"{name}.button", button)
        each.register_capability(CapabilitySpec(f"{name}.power", "Power", requires=("chat_model",)))
        assert each.register_walkthrough(_tour(f"{name}.tour", requires=[f"{name}.power"]))
    api._cleanup_learning()
    service = core.help_service
    assert [spec.id for spec in service.walkthroughs.listed()] == ["plugged.tour"]
    assert service.help_registry.get("plug.page") is None and service.help_registry.get("plugged.page") is not None
    assert not service.ui_target_registry.knows_condition("plug.ready")
    assert service.ui_target_registry.is_met("plugged.ready")
    assert "plug.button" not in service.ui_target_registry.all_target_ids()
    assert service.ui_target_registry.resolve("plugged.button") is button
    assert core.capability_registry.get("plug.power") is None and core.capability_registry.get("plugged.power")
    assert api.register_walkthrough(_tour())                         # and it can be loaded again


@pytest.mark.parametrize("name", ["core.page", "page", "", "plugged.page"])
def test_only_names_of_its_own(api, name):
    for add in (lambda: api.register_help_topic({"id": name, **PAGE}),
                lambda: api.register_walkthrough_condition(name, lambda: True),
                lambda: api.register_ui_target(name, lambda: None),
                lambda: api.register_capability(CapabilitySpec(name, "X"))):
        with pytest.raises(ValueError, match="must start with"):
            add()
    assert not api.register_walkthrough(_tour(name))


def test_nothing_is_replaced(core, api):
    def twice(add):
        add()
        with pytest.raises(ValueError, match="already exists"):
            add()
    twice(lambda: api.register_help_topic({"id": "plug.page", **PAGE}))
    twice(lambda: api.register_walkthrough_condition("plug.ready", lambda: True))
    twice(lambda: api.register_ui_target("plug.button", lambda: None))
    twice(lambda: api.register_capability(CapabilitySpec("plug.power", "Power")))
    assert api.register_walkthrough(_tour()) and not api.register_walkthrough(_tour(title="Other"))
    assert core.help_service.walkthroughs.get("plug.tour").title == "Tour"


def test_a_file_works_like_a_mapping_and_a_bad_one_is_skipped(core, api, tmp_path):
    good, bad = tmp_path / "good.yaml", tmp_path / "bad.yaml"
    good.write_text("id: plug.file\ntitle: From a file\nsteps: [{id: a, title: A, text: x}]\n", encoding="utf-8")
    bad.write_text("id: [plug.bad\n", encoding="utf-8")
    assert api.register_walkthrough(str(good)) and not api.register_walkthrough(str(bad))
    assert not api.register_walkthrough(str(tmp_path / "none.yaml"))
    assert core.help_service.walkthroughs.get("plug.file").plugin_id == "plug"
    assert [problem.name for problem in core.help_service.walkthroughs.problems] == ["bad.yaml", "none.yaml"]


def test_a_definition_cannot_bring_code(core, api, tmp_path):
    path, proof = tmp_path / "evil.yaml", tmp_path / "proof"
    path.write_text(f'id: plug.evil\ntitle: !!python/object/apply:os.system ["touch {proof}"]\n'
                    "steps: [{id: a, title: A, text: x}]\n", encoding="utf-8")
    assert not api.register_walkthrough(str(path)) and not proof.exists()
    step = {"id": "a", "title": "A", "text": "x"}
    assert not api.register_walkthrough(_tour(steps=[{**step, "before_actions": [{"type": "run_python", "code": "1"}]}]))
    assert not api.register_walkthrough(_tour(steps=[{**step, "done_when": {"event": "database_changed"}}]))


def test_a_condition_that_fails_only_waits(core, api):
    calls = []

    def broken():
        calls.append(1)
        raise RuntimeError("plugin mistake")
    api.register_walkthrough_condition("plug.broken", broken)
    targets = core.help_service.ui_target_registry
    assert not targets.is_met("plug.broken") and not targets.is_met("plug.broken") and calls == [1]


def test_a_requirement_says_what_is_missing(core, api):
    api.register_capability(CapabilitySpec("plug.power", "Power", requires=("chat_model",)))
    state = core.capability_service.state("plug.power")
    assert not state.available and state.message.startswith("Power needs")
