"""MemoryManagerService with fake consumers and a fake LLM provider."""
from types import SimpleNamespace

import pytest

from core.models.memory_models import MemoryConsumer
from core.services.system import memory_manager_service as module
from core.services.system.memory_manager_service import MemoryManagerService

GB = 1024 ** 3


class _Provider:
    ai_enabled = True

    def __init__(self, loaded=None, size=0):
        self.loaded = dict(loaded or {})
        self.size = size
        self.loaded_by_papyrus = set(self.loaded)
        self.preloaded, self.unloaded = [], []
        self.keep_alive_source = self.on_out_of_memory = None

    def loaded_models(self):
        return [{"name": name, "size": size, "size_vram": 0} for name, size in self.loaded.items()]

    def unload_model(self, name):
        self.unloaded.append(name)
        self.loaded.pop(name, None)

    def unload_all_models(self):
        for name in list(self.loaded):
            self.unload_model(name)

    def preload_model(self, name):
        self.preloaded.append(name)

    def model_size(self, _name):
        return self.size

    def model_busy(self, _name):
        return False

    def model_idle_seconds(self, _name):
        return 0.0

    def embedding_model_name(self):
        return "nomic-embed-text:latest"


def _service(tmp_path, monkeypatch, available_gb, provider=None, **settings):
    def fake_sample():
        return {"total": 8 * GB, "available": int(available_gb[0] * GB),
                "used": int((8 - available_gb[0]) * GB), "swap_total": 0, "swap_used": 0,
                "app_rss": GB // 2, "children_rss": 0}
    monkeypatch.setattr(module, "sample_system", fake_sample)
    llm = SimpleNamespace(provider=provider, memory_manager=None) if provider else None
    service = MemoryManagerService(user_data_dir=str(tmp_path), llm_manager=llm)
    if settings:
        service.save_settings(settings)
    return service, llm


def test_preload_is_skipped_when_the_model_does_not_fit(tmp_path, monkeypatch):
    provider = _Provider(size=int(6.7 * GB))
    service, llm = _service(tmp_path, monkeypatch, [2.4], provider)
    assert llm.memory_manager is service and provider.keep_alive_source("embed") == "3m"
    assert service.request_preload("gemma4:e2b") is False
    assert provider.preloaded == []
    assert "skipped preload" == service.recent_actions()[0].action
    service.save_settings({"preload_policy": "always"})
    assert service.request_preload("gemma4:e2b") is True and provider.preloaded == ["gemma4:e2b"]


def test_reserve_frees_idle_consumers_cheapest_first(tmp_path, monkeypatch):
    available = [1.0]
    released = []
    provider = _Provider(loaded={"gemma4:e2b": 3 * GB})
    service, _ = _service(tmp_path, monkeypatch, available, provider)

    def trim(level):
        released.append(("pages", level.value))
        available[0] += 0.2
        return int(0.2 * GB)
    service.register_consumer(MemoryConsumer(
        id="viewer_pages", label="Viewer pages", kind="cache",
        usage=lambda: int(0.2 * GB), release=trim, priority=10))
    original_unload = provider.unload_model

    def unload(name):
        original_unload(name)
        available[0] += 3
    provider.unload_model = unload
    grant = service.reserve(1 * GB, "OCR", per_worker=200 * 1024 ** 2, max_workers=4)
    assert released == [("pages", "trim")]
    assert provider.unloaded == ["gemma4:e2b"]
    assert grant.ok and grant.workers == 4
    assert {action.consumer_id for action in service.recent_actions()} == {"viewer_pages", "llm:gemma4:e2b"}


def test_other_apps_models_are_never_unloaded_automatically(tmp_path, monkeypatch):
    provider = _Provider(loaded={"someone-else:7b": 4 * GB})
    provider.loaded_by_papyrus.clear()
    service, _ = _service(tmp_path, monkeypatch, [0.5], provider)
    service.reserve(1 * GB, "test")
    assert provider.unloaded == []
    usage = service.snapshot().consumer("llm:someone-else:7b")
    assert usage and "another app" in usage.label
    service.release("llm:someone-else:7b")              # manual unload still works
    assert provider.unloaded == ["someone-else:7b"]


def test_mode_off_monitors_only(tmp_path, monkeypatch):
    provider = _Provider(loaded={"gemma4:e2b": 3 * GB})
    service, _ = _service(tmp_path, monkeypatch, [0.5], provider, mode="off")
    service.reserve(1 * GB, "test")
    service._handle(("tick",))
    assert provider.unloaded == []


def test_settings_persist_and_exit_unloads_papyrus_models(tmp_path, monkeypatch):
    provider = _Provider(loaded={"gemma4:e2b": 3 * GB})
    service, _ = _service(tmp_path, monkeypatch, [4], provider, idle_minutes_chat=20)
    reopened, _ = _service(tmp_path, monkeypatch, [4], _Provider())
    assert reopened.settings.idle_minutes_chat == 20
    service.shutdown()
    assert provider.unloaded == ["gemma4:e2b"]


def test_plugin_consumers_are_removed_with_the_plugin(tmp_path, monkeypatch):
    service, _ = _service(tmp_path, monkeypatch, [4])
    service.register_consumer(MemoryConsumer(
        id="plugin:laws:index", label="Laws index", kind="cache",
        usage=lambda: GB, release=lambda _level: GB, plugin_id="laws"))
    assert service.snapshot().consumer("plugin:laws:index")
    assert service.registry.remove_by_plugin("laws") == 1
    assert not service.sample().consumer("plugin:laws:index")


@pytest.mark.parametrize("intent_name, command", [
    ("UNLOAD_ALL_MODELS", ("unload_models",)), ("TRIM_CACHES", ("trim",)), ("REFRESH", ("refresh",)),
])
def test_bus_intents_are_queued_not_run_on_the_caller(tmp_path, monkeypatch, intent_name, command):
    from core.events.domains.memory_events import MemoryIntent, MemoryPayload
    service, _ = _service(tmp_path, monkeypatch, [4])
    service._on_intent(MemoryIntent[intent_name], MemoryPayload())
    assert service._commands.get_nowait() == command


def test_no_model_is_loaded_before_the_user_asks_for_one(tmp_path, monkeypatch):
    provider = _Provider(size=GB)
    service, _llm = _service(tmp_path, monkeypatch, [7.0], provider)
    assert service.request_preload("gemma4:e2b") is False and provider.preloaded == []
