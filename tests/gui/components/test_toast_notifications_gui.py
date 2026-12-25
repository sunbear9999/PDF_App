"""Toasts: theme colours, action button, "Don't show again", repeats replace, no stray windows."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget

from core.services.notifications import NotificationAction, NotificationService
from gui.components.dialogs.notifications_settings_tab import NotificationsSettingsTab
from gui.components.notification_wiring import install_toasts

APP = QApplication.instance() or QApplication([])


class Bus(QObject):
    plugin_notification_requested = Signal(str, str, int)
    notification_requested = Signal(object)


@pytest.fixture
def toplevel_watch(monkeypatch):
    shown = []
    original = QWidget.setVisible

    def patched(self, visible):
        if visible and self.isWindow() and self.parent() is None:
            shown.append(type(self).__name__)
        return original(self, visible)

    monkeypatch.setattr(QWidget, "setVisible", patched)
    return shown


def _window():
    window = QMainWindow()
    window.resize(900, 700)
    bus = Bus()
    service = NotificationService(bus, persist=False)
    ctx = SimpleNamespace(bus=bus, notification_service=service, dialog_manager=None)
    manager = install_toasts(window, ctx)
    return window, service, manager


def test_toasts_follow_the_theme_offer_actions_and_can_be_silenced(toplevel_watch):
    window, service, manager = _window()
    window.show()
    manager.update_theme({"bg_panel": "#101010", "warning": "#abcdef", "text_main": "#fefefe"})
    calls = []
    service.register_action("fix", calls.append, on_ui=True)
    service.notify("Two sources are not indexed for meaning search, so some passages can only be found by "
                   "their exact words. Index to fix this.", "warning", title="Meaning search is incomplete",
                   key="cov", can_silence=True, action=NotificationAction("Index now", "fix", {"ids": [1]}))
    APP.processEvents()
    (toast,) = manager.visible_toasts()
    assert "#abcdef" in toast.styleSheet() and "#101010" in toast.styleSheet()
    assert toast.height() > toast.MIN_HEIGHT                         # long text wraps into a taller toast
    assert toast.action_button.text() == "Index now" and toast.silence_button is not None
    toast.action_button.click()
    APP.processEvents()
    assert calls == [{"ids": [1]}]
    service.notify("Again", "warning", key="cov2", can_silence=True)
    APP.processEvents()
    manager.visible_toasts()[-1].silence_button.click()
    APP.processEvents()
    assert service.silenced_keys() == ["cov2"] and not service.notify("Again", key="cov2", cooldown=0)
    assert toplevel_watch == []                                     # toasts are children of the window
    window.close()


def test_a_repeat_replaces_the_visible_copy_and_at_most_four_show():
    window, service, manager = _window()
    window.show()
    for i in range(6):
        service.notify(f"n{i}")
    service.notify("keyed", key="same")
    service.notify("keyed again", key="same", cooldown=0)
    APP.processEvents()
    APP.processEvents()
    messages = [t.notification.message for t in manager.visible_toasts()]
    assert len(messages) <= 4 and messages[-1] == "keyed again" and "keyed" not in messages
    manager._on_notification("legacy slot", "info", 1000)            # old (message, level, duration) slot
    APP.processEvents()
    assert manager.visible_toasts()[-1].notification.message == "legacy slot"
    window.close()


def test_settings_tab_lists_recent_notices_and_brings_hidden_ones_back():
    _window_, service, _manager = _window()
    service.notify("Plugin “x” failed to load", "error")
    service.silence("plugin_failed.x")
    tab = NotificationsSettingsTab(SimpleNamespace(notification_service=service))
    assert "failed to load" in tab.recent.item(0).text() and tab.hidden.item(0).text() == "plugin_failed.x"
    tab.reset_button.click()
    assert tab.hidden.count() == 0 and not tab.reset_button.isEnabled()
