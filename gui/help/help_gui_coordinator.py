"""
gui/help/help_gui_coordinator.py

GUI-side coordinator for the help subsystem.

Handles help_action_requested events that require GUI access:
  - Opening the Help Center dialog
  - Creating and managing the tutorial overlay
  - Activating/deactivating What's This? mode
  - Dispatching F1 help
  - Forwarding approved dock/tab actions to DockManager

Instantiated by MainWindow after all services are ready.
Holds no strong widget references beyond the main window itself.
"""
from __future__ import annotations

import logging
from typing import Optional, TYPE_CHECKING

from PySide6.QtCore import QObject

from core.events.domains.help_events import HelpEvent, HelpIntent
from core.help.walkthrough_loader import RESEARCH_ID
from core.utils.managed_signal_mixin import _ManagedSignalMixin
from gui.help.example_opener import ExampleTutorialOpener
from gui.help.whats_this_handler import WhatsThisHandler
from gui.help.f1_help_handler import handle_f1_help

if TYPE_CHECKING:
    from gui.main_window import MainWindow
    from gui.app_context import AppContext

log = logging.getLogger(__name__)


class HelpGUICoordinator(QObject, _ManagedSignalMixin):
    """
    Bridges help events to GUI actions.

    Created once in MainWindow; owns the WhatsThisHandler and TutorialOverlay
    (overlay is created lazily on the first tutorial start to avoid early
    import issues).
    """

    def __init__(
        self,
        main_window: "MainWindow",
        app_context: "AppContext",
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._init_signal_tracking()
        self._mw = main_window
        self._ctx = app_context
        self._overlay = None  # TutorialOverlay — created lazily
        self._example_opener: Optional[ExampleTutorialOpener] = None

        hs = getattr(app_context, "help_service", None)
        if hs is None:
            log.warning("HelpGUICoordinator: help_service not available on AppContext")
            return

        self._whats_this = WhatsThisHandler(
            hs.ui_target_registry,
            hs.help_registry,
            app_context.bus,
            parent=self,
        )

        # Created now, so it hears the engine's first step_ready, which is emitted while a guide starts.
        self._ensure_overlay()

        self._track_connection(app_context.bus.help_action_requested, self._handle_intent)
        self._track_connection(app_context.bus.help_event_occurred, self._handle_event)
        self._track_connection(app_context.bus.theme_changed, self._on_theme_changed)
        self._example_opener = ExampleTutorialOpener(app_context, self._open_walkthrough, parent=self)

    # ------------------------------------------------------------------
    # Intent dispatch
    # ------------------------------------------------------------------

    def _handle_intent(self, intent, payload) -> None:
        hs = getattr(self._ctx, "help_service", None)

        if intent in (HelpIntent.SHOW_CENTER, HelpIntent.SHOW_TOPIC):
            topic_id = getattr(payload, "topic_id", "") if payload else ""
            initial_tab = (getattr(payload, "data", {}) or {}).get("tab", "") if payload else ""
            self._open_help_center(topic_id, initial_tab=initial_tab)

        elif intent == HelpIntent.SHOW_WELCOME:
            from gui.help.welcome_center import open_welcome
            open_welcome(self._ctx, self._mw)

        elif intent == HelpIntent.SHOW_WALKTHROUGH:
            show_list = bool((getattr(payload, "data", {}) or {}).get("list")) if payload else False
            self._open_walkthrough("" if show_list else getattr(payload, "tutorial_id", "") or RESEARCH_ID)

        elif intent == HelpIntent.START_TUTORIAL:
            self._open_walkthrough(getattr(payload, "tutorial_id", ""))

        elif intent == HelpIntent.SHOW_WHATS_THIS:
            if self._whats_this.is_active():
                self._whats_this.deactivate()
            else:
                self._whats_this.activate()

        elif intent == HelpIntent.SHOW_F1_HELP and hs:
            handle_f1_help(hs.ui_target_registry, self._ctx.bus)

        elif intent == HelpIntent.OPEN_DOCK:
            dock_id = getattr(payload, "dock_id", "") or (getattr(payload, "data", {}) or {}).get("dock_id", "")
            if dock_id:
                dm = getattr(self._mw, "dock_manager", None)
                if dm:
                    dm.spawn(dock_id)

        elif intent == HelpIntent.SELECT_TAB:
            dock_id = getattr(payload, "dock_id", "") or (getattr(payload, "data", {}) or {}).get("dock_id", "")
            tab_index = getattr(payload, "tab_index", 0)
            view_id = getattr(payload, "view_id", "") or (getattr(payload, "data", {}) or {}).get("view_id", "")
            if dock_id:
                self._select_tab(dock_id, tab_index, view_id=view_id)

    def _handle_event(self, event, payload) -> None:
        from core.services.notifications import notify
        if event == HelpEvent.TUTORIAL_COMPLETED:
            notify("Walkthrough finished.", "success")
        elif event == HelpEvent.TUTORIAL_FAILED:
            reason = getattr(payload, "reason", "") if payload else ""
            short = reason[:160] if reason else "A tutorial target could not be found."
            notify(f"Tutorial step unavailable: {short}", "warning", key="help.tutorial_failed")

    # ------------------------------------------------------------------
    # Helper methods
    # ------------------------------------------------------------------

    def _open_help_center(self, topic_id: str = "", initial_tab: str = "") -> None:
        dm = getattr(self._mw, "dialog_manager", None)
        if dm is None:
            log.warning("HelpGUICoordinator: no dialog_manager on main_window")
            return
        from gui.help.help_center_dialog import HelpCenterDialog
        dlg = dm.show(
            HelpCenterDialog,
            key="help_center",
            singleton=True,
            factory=lambda: HelpCenterDialog(self._ctx, parent=self._mw),
        )
        if initial_tab == "tutorials" and dlg is not None and hasattr(dlg, "show_tutorials_tab"):
            dlg.show_tutorials_tab()
        elif topic_id and dlg is not None and hasattr(dlg, "show_topic"):
            dlg.show_topic(topic_id)

    def _open_walkthrough(self, walkthrough_id: str) -> None:
        """Bring the dock forward, at one walkthrough or, without an id, at the list."""
        manager = getattr(self._mw, "dock_manager", None)
        if manager is None:
            return
        if self._example_opener is not None:
            self._example_opener.forget()
        page = manager.spawn("walkthrough").widget()
        if not walkthrough_id:
            page.show_list()
        elif not page.open(walkthrough_id):
            page.show_list()
            from core.services.notifications import notify
            notify("That walkthrough is not part of this version.", "info", key="help.walkthrough_missing")

    def _ensure_overlay(self) -> None:
        """Create the TutorialOverlay once."""
        if self._overlay is not None:
            return
        hs = getattr(self._ctx, "help_service", None)
        if hs is None:
            return
        from gui.help.tutorial_overlay import TutorialOverlay
        tm = getattr(self._ctx, "theme_manager", None)
        theme = tm.get_theme() if tm else {}
        self._overlay = TutorialOverlay(self._mw, hs.tutorial_engine, theme)
        log.debug("HelpGUICoordinator: TutorialOverlay created")

    def _select_tab(self, dock_id: str, tab_index: int = 0, view_id: str = "") -> None:
        dm = getattr(self._mw, "dock_manager", None)
        if dm is None:
            return
        for widget in dm.get_inner_widgets(dock_id):
            if view_id and hasattr(widget, "show_view"):
                widget.show_view(view_id)
                break
            if hasattr(widget, "select_tab"):
                widget.select_tab(tab_index)
                break
            if hasattr(widget, "stacked_widget") and hasattr(widget, "nav_group"):
                btn = widget.nav_group.button(tab_index)
                if btn is not None:
                    btn.setChecked(True)
                widget.stacked_widget.setCurrentIndex(tab_index)
                break
            if hasattr(widget, "setCurrentIndex"):
                widget.setCurrentIndex(tab_index)
                break
            if hasattr(widget, "nav_stack"):
                try:
                    widget.nav_stack.setCurrentIndex(tab_index)
                except Exception:
                    pass
                break

    def _on_theme_changed(self, _intent, theme) -> None:
        if isinstance(theme, dict) and self._overlay is not None:
            self._overlay.apply_theme(theme)

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    def shutdown(self) -> None:
        self._disconnect_all_tracked()
        if self._example_opener is not None:
            self._example_opener.shutdown()
        if self._whats_this and self._whats_this.is_active():
            self._whats_this.deactivate()
