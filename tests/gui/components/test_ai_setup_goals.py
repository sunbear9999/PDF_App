"""AI Setup's first page: what each goal installs, how each state looks, and links to one item."""
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from core.events.domains.ai_setup_events import PIPER_PROGRAM, AISetupIntent
from core.events.event_bus import EventBus
from core.registries.llm_backend_registry import BackendSpec, LLMBackendRegistry, ModelInfo
from core.services.system import setup_items
from core.services.system.install_manager import InstallManager
from gui.components.ai_setup.goals_page import GoalsPage
from gui.components.dialogs.ai_setup_tab import AISetupSettingsTab
from tests.capability_helpers import CHAT_ONLY, EMBEDDINGS_ONLY, EVERYTHING, NONE, SMALL_ONLY, capability_service, install

APP = QApplication.instance() or QApplication([])
MODELS = [ModelInfo("gemma4:e2b", "Gemma 4 E2B", 4.6, "Chat", ["chat", "vision"], requires_vram_gb=3.0),
          ModelInfo("nomic-embed-text", "Nomic Embed Text", .27, "Search", ["embedding"], requires_vram_gb=.5)]


def backend(ident, name):
    return BackendSpec(ident, name, "", "https://example.invalid", lambda: False, lambda: "", lambda _p: None,
                       lambda: None, lambda: [], MODELS, lambda _m, _p: None, lambda _m: None, lambda: None)


class ModelInstalls:
    def __init__(self, queue):
        self.queue, self.started, self.removed, self.release = queue, [], [], threading.Event()

    def start(self, ident):
        self.started.append(ident)
        self.queue.submit(f"dependency:{ident}", ident, lambda _report: self.release.wait(5))

    def remove(self, ident):
        self.removed.append(ident)
        return {"ok": True}


@pytest.fixture
def ctx(tmp_path):
    registry = LLMBackendRegistry()
    for ident, name in (("ollama", "Ollama"), ("llamacpp", "llama.cpp")):
        registry.register(backend(ident, name))
    bus, queue = EventBus(), InstallManager()
    sent = []
    bus.ai_setup_action_requested.connect(lambda intent, payload: sent.append((intent, payload)))
    context = SimpleNamespace(bus=bus, install_manager=queue, model_install_service=ModelInstalls(queue),
                              capability_service=capability_service(NONE, bus), llm_backend_registry=registry,
                              core=SimpleNamespace(user_data_dir=str(tmp_path)), sent=sent)
    yield context
    context.model_install_service.release.set()
    queue.shutdown()


@pytest.fixture
def page(ctx):
    widget = GoalsPage(ctx, {})
    yield widget
    widget.close()


def card(page, target):
    return next(c for s in page.sections.values() for c in s.cards if c.item.target == target)


def targets(items):
    return [item.target for item in items]


def answer(monkeypatch, button, asked=None):
    def question(_parent, _title, text, *_):
        if asked is not None:
            asked.append(text)
        return button
    monkeypatch.setattr(QMessageBox, "question", question)


def test_each_goal_holds_only_what_it_needs(page):
    goals = {goal.id: goal for goal in page._goals}
    assert goals["words"].items == ()
    assert targets(goals["meaning"].items) == ["backend:ollama", "model:nomic-embed-text"]
    assert targets(goals["chat"].items) == ["backend:ollama", "model:gemma4:e2b"]
    assert targets(goals["chat"].extras) == ["model:nomic-embed-text"]
    assert not any(item.kind in {"backend", "model"} for item in goals["extraction"].items)
    assert goals["extraction"].each_on_its_own and goals["media"].each_on_its_own
    for goal in goals.values():
        for item in (*goal.items, *goal.extras):
            assert item.enables and item.download_bytes, item.target


@pytest.mark.parametrize("facts, needed", [
    (NONE, ["backend:ollama", "model:nomic-embed-text"]), (CHAT_ONLY, ["model:nomic-embed-text"]),
    (EMBEDDINGS_ONLY, []), (SMALL_ONLY, ["backend:ollama", "model:nomic-embed-text"])])
def test_only_what_is_missing_is_offered(ctx, page, facts, needed):
    install(ctx.capability_service, facts)
    goal = next(goal for goal in page._goals if goal.id == "meaning")
    assert targets(setup_items.still_needed(goal, facts)) == needed
    assert page.sections["meaning"].install_all.isHidden() is (not needed)


def test_install_all_lists_everything_first_and_keeps_the_order(ctx, page, monkeypatch):
    asked = []
    answer(monkeypatch, QMessageBox.StandardButton.Cancel, asked)
    page.sections["meaning"].install_all.click()
    assert ctx.sent == [] and "Ollama" in asked[0] and "Nomic" in asked[0] and "Total download" in asked[0]
    answer(monkeypatch, QMessageBox.StandardButton.Ok)
    page.sections["meaning"].install_all.click()
    assert [intent for intent, _ in ctx.sent] == [AISetupIntent.INSTALL_BACKEND, AISetupIntent.PULL_MODEL]
    assert ctx.sent[1][1].model_id == "nomic-embed-text"


def test_a_model_brings_the_program_that_runs_it(ctx, page, monkeypatch):
    answer(monkeypatch, QMessageBox.StandardButton.Ok)
    card(page, "model:gemma4:e2b").install.click()
    assert [intent for intent, _ in ctx.sent] == [AISetupIntent.INSTALL_BACKEND, AISetupIntent.PULL_MODEL]
    ctx.sent.clear()
    install(ctx.capability_service, EMBEDDINGS_ONLY)
    card(page, "model:gemma4:e2b").install.click()
    assert [intent for intent, _ in ctx.sent] == [AISetupIntent.PULL_MODEL]


def test_piper_and_a_voice_are_separate_items(ctx, page):
    card(page, "program:piper").install.click()
    assert ctx.sent[-1][0] is AISetupIntent.PULL_TTS_VOICE and ctx.sent[-1][1].voice_id == PIPER_PROGRAM


def shown(c):
    return {name for name in ("install", "cancel", "remove", "switch_on") if not getattr(c, name).isHidden()}


def test_every_state_of_a_card(ctx, page):
    ident = "dependency:gliner_multi"
    c = card(page, ident)
    assert shown(c) == {"install"} and c.state.text() == "Not installed" and "1.2 GB" in c.install.text()
    install(ctx.capability_service, replace(NONE, known=False))
    assert shown(card(page, ident)) == set() and card(page, ident).state.text() == "Checking…"
    install(ctx.capability_service, replace(NONE, dependencies={"gliner_multi": "broken"}))
    assert card(page, ident).install.text() == "Repair"
    install(ctx.capability_service, SMALL_ONLY)
    c = card(page, ident)
    assert shown(c) == {"remove", "switch_on"} and "keep their results" in c.message.text()
    install(ctx.capability_service, replace(SMALL_ONLY, enabled_settings=frozenset({"use_gliner"})))
    assert shown(card(page, ident)) == {"remove"}
    install(ctx.capability_service, EVERYTHING)
    assert shown(card(page, "dependency:tesseract_ocr")) == set()        # the system removes it


def test_another_model_that_does_the_same_is_enough(ctx, page):
    install(ctx.capability_service, CHAT_ONLY)
    c = card(page, "model:gemma4:e2b")
    assert "llama3.2:3b" in c.state.text() and shown(c) == set()


def test_a_running_installation_is_still_there_when_settings_opens_again(ctx, page):
    card(page, "dependency:language_id").install.click()
    assert shown(card(page, "dependency:language_id")) == {"cancel"}
    page.close()
    again = GoalsPage(ctx, {})
    c = card(again, "dependency:language_id")
    assert shown(c) == {"cancel"} and c.state.text() == "Installing"
    c.cancel.click()
    ctx.model_install_service.release.set()
    end = time.monotonic() + 5
    while ctx.install_manager.busy() and time.monotonic() < end:
        APP.processEvents()
        time.sleep(.005)
    APP.processEvents()
    assert shown(c) == {"install"}
    again.close()


def test_a_failed_installation_says_why_and_can_be_tried_again(ctx, page):
    def fail(_report):
        raise RuntimeError("The disk is full.")
    ctx.install_manager.submit("dependency:language_id", "Language", fail)
    end = time.monotonic() + 5
    while ctx.install_manager.busy() and time.monotonic() < end:
        APP.processEvents()
        time.sleep(.005)
    APP.processEvents()
    c = card(page, "dependency:language_id")
    assert c.install.text() == "Try again" and "The disk is full." in c.message.text()


def test_removing_asks_first(ctx, page, monkeypatch):
    install(ctx.capability_service, SMALL_ONLY)
    answer(monkeypatch, QMessageBox.StandardButton.No)
    card(page, "dependency:gliner_multi").remove.click()
    assert ctx.model_install_service.removed == []
    answer(monkeypatch, QMessageBox.StandardButton.Yes)
    card(page, "dependency:gliner_multi").remove.click()
    assert ctx.model_install_service.removed == ["gliner_multi"]


def test_use_in_this_project_switches_the_setting_on_and_nothing_else(ctx, page):
    calls = []
    ctx.model_readiness_service = SimpleNamespace(
        db=None, project_manager=None, allow_without_project=True,
        set_resource_enabled=lambda setting_key, enabled, **_: calls.append((setting_key, enabled)) or {})
    install(ctx.capability_service, SMALL_ONLY)
    card(page, "dependency:geonames_gazetteer").switch_on.click()
    end = time.monotonic() + 5
    while page._settings.busy and time.monotonic() < end:
        APP.processEvents()
        time.sleep(.005)
    assert calls == [("use_gazetteer", True)] and ctx.sent == []


# ------------------------------------------------------------- the whole page

@pytest.fixture
def tab(ctx):
    widget = AISetupSettingsTab(ctx, {})
    widget.resize(700, 420)
    widget.show()
    APP.processEvents()
    yield widget
    widget.close()


def on_screen(tab, widget):
    view = tab._scroll.viewport()
    return view.rect().contains(widget.mapTo(view, widget.rect().topLeft()))


@pytest.mark.parametrize("target", ["backend:ollama", "model:nomic-embed-text", "model:gemma4:e2b",
                                    "dependency:whisper_small", "dependency:gliner_multi", "program:piper", "voice:"])
def test_a_set_up_link_shows_the_exact_item(tab, target):
    tab.focus_item(target)
    for _ in range(5):
        APP.processEvents()
    found = tab._goals.shown_card
    assert found.item.target.startswith(target) and found.isVisible() and on_screen(tab, found)
    assert tab._advanced.isHidden()


def test_links_to_anything_else_open_the_full_list_or_the_switch(tab):
    tab.focus_item("model:something-a-plugin-added")
    APP.processEvents()
    assert not tab._advanced.isHidden()
    tab.focus_item("ai_toggle")
    for _ in range(3):
        APP.processEvents()
    assert on_screen(tab, tab._ai_toggle_btn)


def test_it_fits_a_small_window_without_sideways_scrolling(tab):
    for section in tab._goals.sections.values():
        section.toggle.setChecked(True)
    tab._advanced_toggle.setChecked(True)
    APP.processEvents()
    assert tab._scroll.horizontalScrollBar().maximum() == 0
