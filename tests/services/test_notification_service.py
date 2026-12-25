"""NotificationService: de-duplication, silencing, start-up buffering, actions, plugin API routing."""
import threading
from types import SimpleNamespace

from PySide6.QtCore import QObject, Signal

from core.plugins.papyrus_api import PapyrusAPI
from core.services.notifications import Notification, NotificationAction, NotificationService
from core.services.notifications import service as service_module


class Bus(QObject):
    plugin_notification_requested = Signal(str, str, int)
    notification_requested = Signal(object)


def _service(persist=False):
    bus = Bus()
    shown = []
    bus.notification_requested.connect(shown.append)
    service = NotificationService(bus, persist=persist)
    service.presenter_ready()
    return bus, service, shown


def test_keys_cool_down_once_is_per_session_and_levels_get_durations():
    _bus, service, shown = _service()
    assert service.notify("Indexed", "success", key="k")
    assert not service.notify("Indexed again", "success", key="k")          # within the 30 s cooldown
    assert service.notify("Indexed again", "success", key="k", cooldown=0)
    assert service.notify("Tip", key="tip", once=True)
    assert not service.notify("Tip", key="tip", once=True, cooldown=0)
    assert service.notify("No key repeats", "bogus") and service.notify("No key repeats")
    assert not service.notify("   ")
    assert [n.level for n in shown][-2:] == ["info", "info"]                # unknown level → info
    assert shown[0].duration == 4000
    with_button = service.notify("Fix it", "info", action=NotificationAction("Fix", "fix"))
    assert with_button and shown[-1].duration >= 12000


def test_silenced_keys_persist_and_can_be_reset():
    _bus, service, shown = _service(persist=True)
    service.reset_silenced()
    service.silence("intelligence.index_coverage")
    again = NotificationService(Bus(), persist=True)
    assert again.silenced_keys() == ["intelligence.index_coverage"]
    assert not again.notify("Not indexed", key="intelligence.index_coverage")
    again.reset_silenced()
    assert again.notify("Not indexed", key="intelligence.index_coverage")
    assert service.notify("x", key="other", can_silence=True) and shown[-1].can_silence
    assert service.notify("y", can_silence=True) and not shown[-1].can_silence   # needs a key


def test_notices_before_the_window_are_held_and_the_legacy_signal_is_routed():
    bus = Bus()
    shown = []
    bus.notification_requested.connect(shown.append)
    service = NotificationService(bus, persist=False)
    service.notify("Plugin failed early", "error")
    bus.plugin_notification_requested.emit("Old style", "warning", 2000)
    assert shown == []
    service.presenter_ready()
    assert [(n.message, n.level, n.source) for n in shown] == [
        ("Plugin failed early", "error", "app"), ("Old style", "warning", "legacy")]
    assert shown[1].duration == 2000 and len(service.history()) == 2
    service.detach()
    bus.plugin_notification_requested.emit("After detach", "info", 1000)
    assert len(shown) == 2


def test_actions_run_off_thread_unless_ui_and_failures_become_notices():
    _bus, service, shown = _service()
    done, threads = threading.Event(), []
    service.register_action("work", lambda payload: (threads.append(threading.current_thread().name), done.set()))
    service.register_action("ui", lambda payload: threads.append(("ui", payload["x"])), on_ui=True)
    service.register_action("boom", lambda payload: 1 / 0, on_ui=True, plugin_id="p")
    assert service.run_action(NotificationAction("Go", "work"))
    assert done.wait(2) and threads[0].startswith("notification-action-work")
    assert service.run_action(NotificationAction("Go", "ui", {"x": 1})) and threads[-1] == ("ui", 1)
    assert service.run_action(NotificationAction("Go", "boom")) and "action failed" in shown[-1].message
    service.remove_by_plugin("p")
    assert not service.has_action("boom") and not service.run_action(NotificationAction("Go", "missing"))


def test_module_notify_reaches_the_installed_service_only():
    previous = service_module.current()
    try:
        service_module.install(None)
        assert service_module.notify("nobody listens") is False
        _bus, service, shown = _service()
        service_module.install(service)
        assert service_module.notify("hello", "success") and shown[-1].message == "hello"
    finally:
        service_module.install(previous)


def test_plugin_api_notify_routes_through_the_service_with_scoped_keys_and_actions(tmp_path):
    bus, service, shown = _service()
    core = SimpleNamespace(bus=bus, notification_service=service, user_data_dir=str(tmp_path))
    api = PapyrusAPI(core, plugin_id="zotero")
    api.notify("Synced 3 items", "success", 4000)                       # the existing plugin call, unchanged
    calls = []
    api.register_notification_action("open", calls.append, on_ui=True)
    assert api.notify("Library locked", "warning", key="locked", action_label="Open", action_id="open",
                      action_payload={"a": 1})
    first, second = shown[-2:]
    assert (first.message, first.duration, first.source) == ("Synced 3 items", 4000, "zotero")
    assert second.key == "zotero.locked" and second.can_silence and second.action.action_id == "zotero.open"
    assert service.run_action(second.action) and calls == [{"a": 1}]
    api._cleanup()
    assert not service.has_action("zotero.open")


def test_plugin_api_without_a_service_still_emits_the_legacy_signal(tmp_path):
    bus = Bus()
    legacy = []
    bus.plugin_notification_requested.connect(lambda *args: legacy.append(args))
    api = PapyrusAPI(SimpleNamespace(bus=bus, user_data_dir=str(tmp_path)), plugin_id="old")
    assert api.notify("Hi", "info", 1500) and legacy == [("Hi", "info", 1500)]
    assert isinstance(Notification("x"), Notification)
