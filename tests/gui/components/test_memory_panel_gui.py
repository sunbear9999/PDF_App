"""Settings → Memory tab and the process monitor's memory integration."""
import time
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from core.engine.process_manager import ProcessRegistry
from core.events.event_bus import EventBus
from core.events.domains.memory_events import MemoryEvent, MemoryIntent, MemoryPayload
from core.help.ui_target_registry import UITargetRegistry
from core.models.memory_models import ConsumerUsage, MemoryAction, MemorySettings, MemorySnapshot
from gui.components.dialogs.memory_tab import MemoryTab
from gui.components.memory_donut_widget import memory_slices
from gui.components.process_monitor import ProcessMonitorWidget

APP = QApplication.instance() or QApplication([])
GB = 1024 ** 3


def until(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        APP.processEvents()
        time.sleep(.002)
    APP.processEvents()
    assert predicate()


def _snapshot(pressure="elevated"):
    return MemorySnapshot(
        total=8 * GB, used=6 * GB, available=2 * GB, app_rss=1 * GB, children_rss=GB // 2,
        pressure=pressure, consumers=(
            ConsumerUsage(id="llm:gemma4:e2b", label="gemma4:e2b", kind="model", bytes=3 * GB,
                          idle_seconds=300, state="idle", idle_role="chat", priority=80),
            ConsumerUsage(id="viewer_pages:1", label="PDF viewer pages", kind="cache", bytes=GB // 4),
        ))


class _Service:
    allow_without_project = manages_project_locks = True
    project_manager = db = None

    def __init__(self):
        self.saved = None

    def get_settings(self):
        return MemorySettings().to_dict()

    def save_settings(self, values):
        self.saved = values
        return values

    def latest_snapshot(self):
        return _snapshot()

    def recent_actions(self):
        return [MemoryAction(at=time.time(), consumer_id="llm:x", label="gemma4:e2b", action="unloaded",
                             freed=3 * GB, reason="OCR needed memory")]


def _ctx():
    return SimpleNamespace(bus=EventBus(), memory_manager_service=_Service(),
                           help_service=SimpleNamespace(ui_target_registry=UITargetRegistry()))


def test_slices_add_up_to_total_ram():
    slices = memory_slices(_snapshot(), {})
    assert sum(size for _, size, _ in slices) == 8 * GB
    assert [label for label, _, _ in slices][0] == "gemma4:e2b"


def test_tab_shows_snapshot_and_sends_intents():
    ctx = _ctx()
    requests = []
    ctx.bus.memory_action_requested.connect(lambda intent, payload: requests.append((intent, payload)))
    tab = MemoryTab(ctx, {})
    tab.show()
    assert "75%" in tab.summary.text() and "Elevated" in tab.pressure.text()
    assert tab.model.rowCount() == 2 and "gemma4:e2b" in tab.actions.stringList()[0]
    assert (MemoryIntent.SET_SAMPLING, True) in [(i, p.fast) for i, p in requests]
    tab.table.selectRow(0)
    tab.unload_selected()
    intent, payload = requests[-1]
    assert intent == MemoryIntent.UNLOAD and payload.consumer_id == "llm:gemma4:e2b" and payload.level == "unload"
    tab.unload_models()
    assert requests[-1][0] == MemoryIntent.UNLOAD_ALL_MODELS
    ctx.bus.memory_state_changed.emit(MemoryEvent.SNAPSHOT, MemoryPayload(snapshot=_snapshot("critical")))
    until(lambda: "Critical" in tab.pressure.text())
    tab.reserve.setValue(25)
    tab.apply_changes()
    until(lambda: ctx.memory_manager_service.saved is not None)
    assert ctx.memory_manager_service.saved["reserve_percent"] == 25
    tab.hide()
    assert requests[-1][0] == MemoryIntent.SET_SAMPLING and requests[-1][1].fast is False
    tab.deleteLater()


def test_process_monitor_shows_memory_and_opens_the_panel(monkeypatch):
    ctx = _ctx()
    opened = []
    monkeypatch.setattr("gui.components.process_monitor.open_memory_panel",
                        lambda app_context, parent=None: opened.append(app_context))
    widget = ProcessMonitorWidget(ProcessRegistry(), {}, app_context=ctx)
    ctx.bus.memory_state_changed.emit(MemoryEvent.SNAPSHOT, MemoryPayload(snapshot=_snapshot()))
    until(lambda: "75% RAM" in widget.text())
    assert "RAM (" in widget.text()
    assert "6.0 / 8.0 GB" in widget.popup.memory_label.text()
    widget.popup.memory_button.click()
    assert opened == [ctx]
