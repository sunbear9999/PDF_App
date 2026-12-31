"""Follows the links help texts may contain (core/help/markup.py), from any place that shows such a text."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox, QWidget

from core.events.domains.help_events import HelpIntent, HelpPayload


def follow_link(app_context, address: str, parent: Optional[QWidget] = None) -> bool:
    """False for an address outside the list: nothing happens then."""
    kind, _, target = address.partition(":")
    ask = app_context.bus.help_action_requested.emit
    if kind in ("http", "https"):
        ask_before_browser(QUrl(address), parent)
    elif kind == "topic":
        ask(HelpIntent.SHOW_TOPIC, HelpPayload(topic_id=target))
    elif kind == "tutorial":
        ask(HelpIntent.START_TUTORIAL, HelpPayload(tutorial_id=target))
    elif kind == "walkthrough":
        ask(HelpIntent.SHOW_WALKTHROUGH, HelpPayload())
    elif kind == "dock":
        ask(HelpIntent.OPEN_DOCK, HelpPayload(dock_id=target))
    elif kind == "settings":
        from gui.components.capability_gate import open_ai_setup
        open_ai_setup(app_context, target, parent)
    else:
        return False
    return True


def ask_before_browser(url: QUrl, parent: Optional[QWidget] = None) -> None:
    text = f"Open this address in your web browser?\n\n{url.toString()}"
    if QMessageBox.question(parent, "Open web page", text) == QMessageBox.StandardButton.Yes:
        QDesktopServices.openUrl(url)
