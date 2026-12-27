"""Connect NotificationService to the toast presenter and register GUI actions.

Core code offers buttons by action id ("app.open_ai_setup", …) without importing
the GUI; the callbacks that need widgets are registered here, on the Qt thread.
"""
from __future__ import annotations

from core.services.notifications.models import OPEN_AI_SETUP, OPEN_MEMORY_SETTINGS, OPEN_NOTIFICATION_SETTINGS
from gui.components.toast_manager import ToastManager


def open_settings(app_context, parent=None, focus: str = "", target: str = ""):
    """Open (or raise) the global Settings dialog, optionally on one tab."""
    from gui.components.dialogs.settings_dialog import GlobalSettingsDialog
    manager = getattr(app_context, "dialog_manager", None)
    if manager is None:
        return None
    dialog = manager.show(
        GlobalSettingsDialog, key="global_settings", singleton=True,
        factory=lambda: GlobalSettingsDialog(app_context, parent=parent))
    method = getattr(dialog, f"focus_{focus}", None) if focus else None
    if callable(method):
        method(target) if target else method()
    return dialog


def install_toasts(main_window, app_context) -> ToastManager:
    service = getattr(app_context, "notification_service", None)
    manager = ToastManager(main_window, service)
    bus = getattr(app_context, "bus", None)
    if bus is not None and hasattr(bus, "notification_requested"):
        bus.notification_requested.connect(manager.show_notification)
    if service is None:
        return manager

    def settings_action(focus: str):
        return lambda payload: open_settings(app_context, main_window, focus, str((payload or {}).get("target", "")))

    service.register_action(OPEN_AI_SETUP, settings_action("ai_setup"), on_ui=True)
    service.register_action(OPEN_MEMORY_SETTINGS, settings_action("memory"), on_ui=True)
    service.register_action(OPEN_NOTIFICATION_SETTINGS, settings_action("notifications"), on_ui=True)
    from gui.components.todo_add import install_todo_actions
    install_todo_actions(app_context)            # "Show" / "Undo" on To-do toasts
    service.presenter_ready()
    return manager
