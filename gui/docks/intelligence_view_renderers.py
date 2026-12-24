"""Which widget an Intelligence tab shows.

``IntelligenceViewSpec.renderer_id`` picks the widget. List-style views (the
default ``intelligence.artifact_list`` and the built-in tree renderers) become an
``IntelligenceViewPanel``; a renderer registered here builds its own widget
instead (``factory(ctx, dock) -> QWidget``). Tabs are materialised only when first
selected, so restoring a session does not build every view; Overview and "On this
page" are built at once (the page panel must hear reading positions from the start).

A custom widget may define ``shutdown()``; the dock calls it when it closes.
"""
from __future__ import annotations

from typing import Callable, Dict, Optional, Tuple

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QTabWidget, QWidget

from gui.docks.intelligence_tab_strip import FALLBACK_ICON, IntelligenceTabs

EAGER_VIEWS = ("overview", "on_this_page")
Factory = Callable[[object, object], QWidget]
_FACTORIES: Dict[str, Tuple[Factory, Optional[str]]] = {}


def register_renderer(renderer_id: str, factory: Factory, plugin_id: Optional[str] = None) -> None:
    if not renderer_id or not callable(factory):
        raise ValueError("A renderer needs an id and a factory.")
    _FACTORIES[renderer_id] = (factory, plugin_id)


def remove_by_plugin(plugin_id: str) -> None:
    for renderer_id in [key for key, (_f, owner) in _FACTORIES.items() if owner == plugin_id]:
        _FACTORIES.pop(renderer_id, None)


def factory_for(renderer_id: str) -> Optional[Factory]:
    entry = _FACTORIES.get(renderer_id or "")
    return entry[0] if entry else None


def build_tabs(dock) -> QTabWidget:
    tabs = IntelligenceTabs(lambda widget: _icon(dock, widget))
    for spec in dock.registry.all() if dock.registry else []:
        widget = _eager_widget(dock, spec.id) or QWidget(tabs)    # the rest are built when first selected
        widget.setProperty("intelligence_view_id", spec.id)
        widget.setAccessibleName(f"Intelligence {spec.label}")
        widget.setAccessibleDescription(spec.description or spec.empty_state)
        index = tabs.addTab(widget, spec.label.replace("&", "&&"))
        tabs.setTabToolTip(index, spec.description or spec.empty_state)
    tabs.setDocumentMode(True)
    return tabs


def _eager_widget(dock, view_id: str) -> Optional[QWidget]:
    if view_id == "overview":
        from gui.components.intelligence_overview import IntelligenceOverview
        return IntelligenceOverview(dock.ctx, dock)
    if view_id == "on_this_page":
        from gui.components.reading_page_panel import ReadingPagePanel
        dock.page_panel = ReadingPagePanel(dock.ctx, dock, collapsible=False)
        return dock.page_panel
    return None


def _icon(dock, widget) -> str:
    view_id = widget.property("intelligence_view_id") if widget is not None else ""
    spec = dock.registry.get(view_id) if dock.registry and view_id else None
    return (spec.icon if spec is not None else "") or FALLBACK_ICON


def ensure_current_panel(dock) -> None:
    """Replace the selected tab's placeholder with its real widget."""
    tabs = dock.tabs
    index = tabs.currentIndex()
    placeholder = tabs.widget(index) if index >= 0 else None
    view_id = placeholder.property("intelligence_view_id") if placeholder else ""
    if not view_id or view_id in EAGER_VIEWS or view_id in dock._panels or view_id in dock._custom_panels:
        return
    spec = dock.registry.get(view_id) if dock.registry else None
    factory = factory_for(spec.renderer_id) if spec is not None else None
    if factory is not None:
        widget = factory(dock.ctx, dock)
        widget.setProperty("intelligence_view_id", view_id)
        dock._custom_panels[view_id] = widget
    else:
        widget = dock._tree_view(view_id)
    label, tip = tabs.tabText(index), tabs.tabToolTip(index)
    with QSignalBlocker(tabs):
        tabs.removeTab(index)
        tabs.insertTab(index, widget, label)
        tabs.setTabToolTip(index, tip)
        tabs.setCurrentIndex(index)
    placeholder.deleteLater()


def shutdown_custom(dock) -> None:
    for widget in dock._custom_panels.values():
        if hasattr(widget, "shutdown"):
            widget.shutdown()


def _reading_list(ctx, dock) -> QWidget:
    from gui.components.reading_list.panel import ReadingListPanel
    return ReadingListPanel(ctx, dock, dock)


register_renderer("intelligence.reading_list", _reading_list)
