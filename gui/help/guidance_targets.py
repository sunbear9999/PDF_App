"""
gui/help/guidance_targets.py

Tells tutorials *how the user* opens a dock or picks a tab, so a step's
``open_dock`` / ``select_tab`` action becomes "Click Research Assistant"
(spotlighted, continuing once the dock is open) instead of Papyrus opening it.
See ``core/help/guidance.py``.

Registers, on the UITargetRegistry:
  * conditions ``dock_open.<dock_id>`` (the dock is *showing*, not just open behind
    another tab), ``research_tab.<index>``, ``intel_view.<view_id>``;
  * targets ``research.tab_button.<index>``, ``intelligence.tab_strip``, ``search.manual_input``,
    ``dock_tab.<dock_id>`` (the tab bar holding a dock that sits behind another tab);
  * the guide provider that maps actions to those.
Add a dock's toolbar opener to ``TOOLBAR_OPENERS`` when it gets its own button;
docks without one are found through the Other Tools menu.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import QDockWidget, QTabBar

from core.help.ui_target_registry import is_showing
from core.registries import local_features, release_availability
from gui.help.feature_targets import install_feature_targets
from gui.icons import split_symbol

TOOLBAR_OPENERS = {        # dock id → (target id, button text)
    "research": ("toolbar.research_btn", "Research Assistant"),
    "workspaces": ("toolbar.workspace_btn", "Workspace"),
    "essays": ("toolbar.essays_btn", "Writing"),
    "intelligence": ("toolbar.intelligence_btn", "Intelligence"),
    "walkthrough": ("toolbar.help_btn", "Help → All Guided Walkthroughs"),
}
OTHER_TOOLS = ("toolbar.other_tools_btn", "Other Tools")
DOCK_ALIASES = {"workspace": "workspaces"}
RESEARCH_TABS = {0: "Chat", 2: "Brainstorm", 3: "Search",
                 **{index: label for index, _icon, label in
                    local_features.call("research_nav", package=local_features.GUI, default=[])}}
TAB_FEATURES = local_features.call("research_tab_features", package=local_features.GUI, default={})


def install_guidance(registry, main_window, app_context) -> None:
    dm = main_window.dock_manager
    core = getattr(app_context, "core", None)
    views = getattr(core, "intelligence_view_registry", None)

    def inner(dock_id: str):
        widgets = dm.get_inner_widgets(dock_id)
        return widgets[0] if widgets else None

    def research():
        """The Research Assistant is itself the dock (its ``widget()`` is only a container)."""
        docks = dm.get_instances("research")
        return docks[0] if docks else None

    def docks(dock_id: str) -> list:
        if dock_id == "source_viewer":
            dock = getattr(main_window, "pdf_dock", None)
            return [dock] if dock is not None else []
        return list(dm.get_instances(dock_id))

    def dock_open(dock_id: str) -> bool:
        return any(is_showing(dock) for dock in docks(dock_id))

    def behind_tab(dock_id: str):
        """The open dock that another tab of its group covers, if that is the only way it is open."""
        if dock_open(dock_id):
            return None
        return next((d for d in docks(dock_id) if d.isVisible() and not d.isFloating()
                     and tab_bar_of(d) is not None), None)

    def tab_bar_of(dock):
        title = dock.windowTitle()
        for bar in main_window.findChildren(QTabBar):
            if bar.parentWidget() is dock.parentWidget() and bar.isVisible() and any(
                    bar.tabText(i) == title for i in range(bar.count())):
                return bar
        return None

    def research_tab(index: int) -> bool:
        group = getattr(research(), "nav_group", None)
        return bool(dock_open("research") and group is not None and group.checkedId() == index)

    def intel_view(view_id: str) -> bool:
        tabs = getattr(inner("intelligence"), "tabs", None)
        current = tabs.currentWidget() if tabs is not None else None
        return bool(dock_open("intelligence") and current is not None
                    and current.property("intelligence_view_id") == view_id)

    for index in RESEARCH_TABS:
        registry.register_resolver(
            f"research.tab_button.{index}",
            lambda i=index: getattr(getattr(research(), "nav_group", None), "button", lambda _i: None)(i))
    registry.register_resolver(
        "intelligence.tab_strip", lambda: getattr(getattr(inner("intelligence"), "tabs", None), "strip_area", None))
    registry.register_resolver(
        "search.manual_input",
        lambda: getattr(getattr(getattr(research(), "tab_search", None), "manual_search", None),
                        "input_field", None))

    registry.register_condition_family("dock_open", lambda d: dock_open(DOCK_ALIASES.get(d, d)))
    registry.register_condition_family("research_tab", lambda i: i.isdigit() and research_tab(int(i)))
    registry.register_condition_family("intel_view", intel_view)
    registry.register_resolver("dock.explorer", lambda: main_window.findChild(QDockWidget, "DocExplorerDock"))

    def menu_name(dock_id: str) -> str:
        defn = dm.registry.get(dock_id)
        return "Source Viewer" if dock_id == "source_viewer" else (split_symbol(defn.menu_name)[1] if defn else dock_id)

    def view_label(view_id: str) -> str:
        spec = views.get(view_id) if views is not None else None
        return spec.label if spec is not None else view_id

    def provider(action: dict) -> Optional[dict]:
        dock_id = DOCK_ALIASES.get(action.get("dock_id", ""), action.get("dock_id", ""))
        if action.get("type") == "open_dock":
            if dock_id not in dm.registry and dock_id != "source_viewer":
                return None
            hidden = behind_tab(dock_id)
            if hidden is not None:
                registry.register_resolver(
                    f"dock_tab.{dock_id}",
                    lambda d=dock_id: next((tab_bar_of(x) for x in docks(d) if tab_bar_of(x)), None))
                return {"target_id": f"dock_tab.{dock_id}", "done": f"dock_open.{dock_id}",
                        "text": f"**{menu_name(dock_id)}** is already open, behind another tab. Click its "
                                f"**{hidden.windowTitle().replace('&&', '&')}** tab here to bring it to the front."}
            return _open_dock_guide(dock_id, menu_name(dock_id))
        if action.get("type") == "select_tab" and dock_id == "research":
            index = int(action.get("tab_index", 0) or 0)
            if index not in RESEARCH_TABS or not release_availability.is_available(TAB_FEATURES.get(index, "")):
                return None                         # a tab this version leaves out has no button to show
            return {"target_id": f"research.tab_button.{index}", "done": f"research_tab.{index}",
                    "text": f"Click the **{RESEARCH_TABS.get(index, 'highlighted')}** tab on the left edge "
                            "of the Research Assistant."}
        if action.get("type") == "select_tab" and dock_id == "intelligence" and action.get("view_id"):
            view_id = action["view_id"]
            return {"target_id": "intelligence.tab_strip", "done": f"intel_view.{view_id}",
                    "text": f"Click the **{view_label(view_id)}** tab here. Hover over an emoji tab to see "
                            "its name; scroll the bar sideways if it is out of view."}
        return None

    registry.set_guide_provider(provider)
    install_feature_targets(registry, main_window)


def _open_dock_guide(dock_id: str, name: str) -> Optional[dict]:
    if not dock_id:
        return None
    if dock_id == "source_viewer":
        return {"target_id": "dock.explorer", "done": "dock_open.source_viewer",
                "text": "Double-click a source in the **Document Explorer** to open it in the Source Viewer."}
    target, label = TOOLBAR_OPENERS.get(dock_id) or OTHER_TOOLS
    text = (f"Click **{label}** in the toolbar to open it." if dock_id in TOOLBAR_OPENERS
            else f"Click **{label}** in the toolbar, then choose **{name}**.")
    return {"target_id": target, "done": f"dock_open.{dock_id}", "text": text}
