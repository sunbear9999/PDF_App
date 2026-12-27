"""
core/services/help_service.py

Headless service that owns the help subsystem: registries, tutorial engine,
progress store, and content loading.

Instantiated in PapyrusCore; exposed via AppContext and PapyrusAPI.
GUI interaction (opening dialogs, overlays) is handled by HelpGUICoordinator
in the gui/help/ layer — this service has no widget imports.
"""
from __future__ import annotations

import logging
from typing import Optional, TYPE_CHECKING

from PySide6.QtCore import QObject

from core.help.help_registry import HelpRegistry
from core.help.tutorial_registry import TutorialRegistry
from core.help.ui_target_registry import UITargetRegistry
from core.help.action_executor import ApprovedActionExecutor
from core.help.tutorial_engine import TutorialEngine
from core.help.progress_store import ProgressStore
from core.help.content_loader import load_builtin_topics
from core.help.walkthrough_loader import RESEARCH_ID, WALKTHROUGHS_DIR, load_research_walkthrough
from core.help.walkthrough_registry import WalkthroughRegistry
from core.events.domains.help_events import HelpIntent, HelpEvent, HelpEventPayload
from core.utils.managed_signal_mixin import _ManagedSignalMixin

if TYPE_CHECKING:
    from core.events.event_bus import EventBus

log = logging.getLogger(__name__)


# Ad-hoc guides (walkthrough "Show me"): not saved as completed tutorials, failures reported inline.
AD_HOC_PREFIXES = ("_spotlight.", "_guide.")


class HelpService(QObject, _ManagedSignalMixin):
    """
    Coordinates the help registries, tutorial engine, and progress store.

    Plugins register content with api.register_help_topic / api.register_walkthrough.
    The GUI coordinator connects to tutorial_engine signals to drive the overlay.
    """

    def __init__(self, event_bus: "EventBus", parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._init_signal_tracking()
        self._bus = event_bus

        # Registries
        self.help_registry = HelpRegistry()
        self.tutorial_registry = TutorialRegistry()
        self.walkthroughs = WalkthroughRegistry(self.tutorial_registry)
        self.ui_target_registry = UITargetRegistry()
        self.progress_store = ProgressStore()

        # Engine
        self.action_executor = ApprovedActionExecutor(self.ui_target_registry, event_bus)
        self.tutorial_engine = TutorialEngine(
            self.tutorial_registry,
            self.ui_target_registry,
            self.action_executor,
            event_bus,
            parent=self,
        )

        # Relay engine events back to the bus for interested listeners
        self._track_connection(self.tutorial_engine.tutorial_completed, self._on_tutorial_completed)
        self._track_connection(self.tutorial_engine.tutorial_cancelled, self._on_tutorial_cancelled)
        self._track_connection(self.tutorial_engine.tutorial_failed, self._on_tutorial_failed)

        # Handle service-side intents from the bus
        self._track_connection(event_bus.help_action_requested, self._handle_intent)

        # Load built-in content (failures are logged, never raised)
        load_builtin_topics(self.help_registry)
        self.walkthroughs.load_folder(WALKTHROUGHS_DIR)

    @property
    def walkthrough_spec(self):
        """The Guided Research Walkthrough; when its file is broken, one step that says why."""
        return self.walkthroughs.get(RESEARCH_ID) or load_research_walkthrough()

    # ------------------------------------------------------------------
    # Intent handling
    # ------------------------------------------------------------------

    def _handle_intent(self, intent, payload) -> None:
        if intent == HelpIntent.STOP_TUTORIAL:
            self.tutorial_engine.cancel()
        elif intent == HelpIntent.RESET_PROGRESS:
            self.progress_store.reset_all_walkthroughs()
            log.info("HelpService: walkthrough progress reset")
        # GUI-only intents (START_TUTORIAL, SHOW_WALKTHROUGH, SHOW_CENTER, SHOW_TOPIC, SHOW_WHATS_THIS, SHOW_F1_HELP,
        # OPEN_DOCK, SELECT_TAB) are handled by HelpGUICoordinator — no-op here.

    # ------------------------------------------------------------------
    # Engine event relay
    # ------------------------------------------------------------------

    def _on_tutorial_completed(self, tutorial_id: str) -> None:
        if tutorial_id.startswith(AD_HOC_PREFIXES):
            return
        self.walkthrough_finished(tutorial_id)

    def walkthrough_finished(self, tutorial_id: str) -> None:
        """Remember it and tell the interface and plugins."""
        self.progress_store.mark_completed(tutorial_id)
        self._bus.help_event_occurred.emit(
            HelpEvent.TUTORIAL_COMPLETED,
            HelpEventPayload(tutorial_id=tutorial_id),
        )

    def _on_tutorial_cancelled(self, tutorial_id: str) -> None:
        self._bus.help_event_occurred.emit(
            HelpEvent.TUTORIAL_CANCELLED,
            HelpEventPayload(tutorial_id=tutorial_id),
        )

    def _on_tutorial_failed(self, tutorial_id: str, reason: str) -> None:
        if tutorial_id.startswith(AD_HOC_PREFIXES):
            return                    # the walkthrough panel that started it says why, inline
        self._bus.help_event_occurred.emit(
            HelpEvent.TUTORIAL_FAILED,
            HelpEventPayload(tutorial_id=tutorial_id, reason=reason),
        )

    def shutdown(self) -> None:
        """Disconnect all tracked signal connections. Called on app close."""
        self._disconnect_all_tracked()
