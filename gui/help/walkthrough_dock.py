"""The Guided Walkthroughs dock: the list, and the one being followed."""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtWidgets import QStackedWidget, QVBoxLayout, QWidget

from core.help.walkthrough_loader import RESEARCH_ID
from gui.help.walkthrough_browser import WalkthroughBrowser
from gui.help.walkthrough_player import WalkthroughPlayer

log = logging.getLogger(__name__)


class _Pages(QStackedWidget):
    """The list and the player scroll by themselves. Without this, the dock's own scroll area would give
    them their full height, and in a low window "Next" would lie below the edge."""

    def hasHeightForWidth(self) -> bool:
        return False


class WalkthroughDock(QWidget):
    """Opens where the user left off: at the walkthrough last on screen, or else at the list."""

    def __init__(self, app_context, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._ctx = app_context
        service = app_context.help_service
        self._registry, self._store = service.walkthroughs, service.progress_store
        self.player: Optional[WalkthroughPlayer] = None
        self._stack = _Pages(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)
        self.browser = WalkthroughBrowser(app_context, self._stack)
        self.browser.chosen.connect(self.open)
        self._stack.addWidget(self.browser)
        self._bind_shortcuts()
        bus = getattr(app_context, "bus", None)
        if hasattr(bus, "plugin_unloaded"):
            bus.plugin_unloaded.connect(self._plugin_removed)
        self.open(self._store.last_walkthrough())

    def open(self, walkthrough_id: str) -> bool:
        """Show a walkthrough at the user's place in it. False when there is none with this id."""
        if self.player is not None and self.player.session.spec.id == walkthrough_id:
            self._stack.setCurrentWidget(self.player)
            return True
        spec = self._registry.get(walkthrough_id) if walkthrough_id else None
        if spec is None:
            return False
        self._close_player()
        self.player = WalkthroughPlayer(self._ctx, spec, self._stack)
        self.player.list_requested.connect(self.show_list)
        if spec.id == RESEARCH_ID:                          # it can also become a To-do plan
            from gui.components.todo_add_points import attach_walkthrough_plan
            attach_walkthrough_plan(self.player, self._ctx)
        self._stack.addWidget(self.player)
        self._stack.setCurrentWidget(self.player)
        self._store.set_last_walkthrough(spec.id)
        return True

    def show_list(self) -> None:
        self._close_player()
        self._stack.setCurrentWidget(self.browser)
        self._store.set_last_walkthrough("")

    def shutdown(self) -> None:
        """The panel is being closed (gui/managers/dock_manager.py)."""
        self._close_player()

    def _close_player(self) -> None:
        player, self.player = self.player, None
        if player is not None:
            player.shutdown()
            self._stack.removeWidget(player)
            player.deleteLater()

    def _plugin_removed(self, _plugin_id: str) -> None:
        if self.player is not None and self._registry.get(self.player.session.spec.id) is None:
            self.show_list()

    # ------------------------------------------------------------- keyboard

    def _bind_shortcuts(self) -> None:
        keys = getattr(self._ctx, "keybinding_registry", None)
        if keys is None or not hasattr(keys, "bind"):
            return
        for key_id, action in (("app.walkthrough_show_where", "show_where"), ("app.walkthrough_next", "go_next"),
                               ("app.walkthrough_prev", "go_prev")):
            try:
                keys.bind(key_id, lambda name=action: self._play(name), self)
            except Exception:
                log.debug("Walkthrough: could not bind %s", key_id)

    def _play(self, action: str) -> None:
        if self.player is not None:
            getattr(self.player, action)()

    def update_theme(self, theme=None) -> None:
        if self.player is not None:
            self.player.update_theme(theme)
        self.browser.refresh()
