"""Exercise actual viewer construction and the settings/toolbar signal path."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from core.events.domains.gui_events import GuiEvent, GuiPayload
from core.events.event_bus import EventBus
from core.models.display_settings import SourceViewerDisplaySettings
from core.services.gui_bridge.source_viewer_settings_service import SourceViewerSettingsService
from gui.components.pdf_viewer import PDFViewer
from gui.components.source_viewer_host import SourceViewerHost

APP = QApplication.instance() or QApplication([])


@pytest.fixture
def widgets():
    created = []
    yield created
    for widget in reversed(created):
        widget.close()
        widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_first_settings_event_and_direct_theme_toggle(widgets, monkeypatch):
    viewer = PDFViewer()
    widgets.append(viewer)
    rerender = Mock()
    monkeypatch.setattr(viewer, "_force_full_rerender", rerender)
    assert (viewer.dark_mode_enabled, viewer.theme_mode_enabled) == (False, False)
    viewer._on_gui_action(GuiEvent.SOURCE_VIEWER_SETTINGS_CHANGED,
                          GuiPayload(settings=SourceViewerDisplaySettings()))
    rerender.assert_not_called()
    viewer.toggle_theme_mode()
    assert (viewer.dark_mode_enabled, viewer.theme_mode_enabled) == (False, True)
    rerender.assert_called_once()


@pytest.mark.parametrize("mode", ["dark_mode_enabled", "theme_mode_enabled"])
def test_viewer_inherits_current_settings_and_toolbar_does_not_undo_them(
        widgets, monkeypatch, mode):
    service = SourceViewerSettingsService()
    service.set_settings(replace(SourceViewerDisplaySettings(), **{mode: True}))
    ctx = SimpleNamespace(source_viewer_settings_service=service,
                          bus=EventBus.get_instance())
    viewer = PDFViewer(ctx)
    widgets.append(viewer)
    assert getattr(viewer, mode) is True
    rerender = Mock()
    monkeypatch.setattr(viewer, "_force_full_rerender", rerender)
    host = SourceViewerHost(ctx)
    widgets.append(host)
    host._viewers["pdf"] = host.pdf_viewer = viewer
    button = host._dark_mode_btn if mode == "dark_mode_enabled" else host._theme_mode_btn
    button.click()
    assert getattr(viewer, mode) is False
    assert getattr(service.get_settings(), mode) is False
    assert rerender.call_count == 1
    button.click()
    assert getattr(viewer, mode) is True
    assert getattr(service.get_settings(), mode) is True
    assert rerender.call_count == 2
    other = host._theme_mode_btn if mode == "dark_mode_enabled" else host._dark_mode_btn
    other.click()
    assert getattr(viewer, mode) is False
    assert viewer.dark_mode_enabled != viewer.theme_mode_enabled
    assert rerender.call_count == 3
    # Reading-link changes must not invalidate rendered PDF images.
    service.set_settings(replace(service.get_settings(), smart_links_enabled=False))
    assert rerender.call_count == 3
