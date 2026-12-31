# gui/managers/dock_manager.py
from dataclasses import dataclass
from typing import Callable, List, Dict, Optional
import traceback

from PySide6.QtWidgets import QDockWidget, QMessageBox
from PySide6.QtCore import QEvent, QObject, Qt, QTimer
import shiboken6

from gui.help.dock_help import attach_dock_help
from gui.managers.dock_placement import DockPlacement
from gui.icons import with_spec
from gui.utils.window_fit import SMALLEST_DOCK, fit_dock

@dataclass
class DockDefinition:
    id: str
    object_name_prefix: str
    menu_name: str
    area: Qt.DockWidgetArea
    is_singleton: bool
    factory: Callable[['MainWindow'], QDockWidget]
    plugin_id: str = ""

class _ShutDownOnClose(QObject):
    """Qt deletes a closed dock without telling the widget inside it, so its last changes would stay unsaved
    and its workers running. This calls the widget's ``shutdown()`` first."""

    def eventFilter(self, dock, event) -> bool:
        if event.type() == QEvent.Type.Close:
            _shut_down(dock.widget())
        return False


def _shut_down(inner) -> None:
    if hasattr(inner, "shutdown"):
        try:
            inner.shutdown()
        except Exception:                       # closing must go on; the log says what went wrong
            traceback.print_exc()


class DockManager:
    def __init__(self, main_window):
        self.window = main_window
        self.registry: Dict[str, DockDefinition] = {}
        self.instances: Dict[str, List[QDockWidget]] = {}
        self.placement = DockPlacement(main_window)   # new docks open opposite the active one

    def register(self, definition: DockDefinition):
        self.registry[definition.id] = definition
        self.instances[definition.id] = []

    @staticmethod
    def configure_dock(dock: QDockWidget, closable: bool = True):
        features = (
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
        )
        if closable:
            features |= QDockWidget.DockWidgetFeature.DockWidgetClosable
        dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        dock.setFeatures(features)
        dock.setMinimumSize(SMALLEST_DOCK)

    def get_instances(self, dock_id: str) -> List[QDockWidget]:
        """Safely returns alive docks, automatically stripping out deleted C++ objects."""
        if dock_id not in self.instances: return []
        # Filter out docks that were closed/deleted by the user
        valid_docks = [d for d in self.instances[dock_id] if shiboken6.isValid(d)]
        self.instances[dock_id] = valid_docks
        return valid_docks

    def spawn(self, dock_id: str) -> QDockWidget:
        if dock_id not in self.registry:
            raise ValueError(f"Dock '{dock_id}' is not registered.")

        defn = self.registry[dock_id]
        inst_list = self.get_instances(dock_id)

        # 1. Singleton Check
        if defn.is_singleton and inst_list:
            dock = inst_list[0]
            self.configure_dock(dock, closable=True)
            docked = (not dock.isFloating()
                      and self.window.dockWidgetArea(dock) != Qt.DockWidgetArea.NoDockWidgetArea)
            dock.show()
            dock.raise_()               # already placed by the user: bring it forward, never move it
            if not docked:
                QTimer.singleShot(0, dock, lambda d=dock, df=defn: self._arrange_right_side(d, df))
            elif dock.width() <= SMALLEST_DOCK.width():
                self.placement.widen_later(dock)      # squeezed to nothing, not sized by the user
            return dock

        # 2. Instantiate via Factory
        try:
            dock = defn.factory(self.window)
        except Exception as exc:
            message = f"Could not open {defn.menu_name}: {exc}"
            print(message)
            traceback.print_exc()
            status = self.window.statusBar() if hasattr(self.window, "statusBar") else None
            if status:
                status.showMessage(message, 6000)
            QMessageBox.critical(self.window, "Dock Error", message)
            raise
        if defn.plugin_id:
            dock.setProperty("papyrus_plugin_id", defn.plugin_id)
            from gui.theme.plugin_widgets import mark_plugin_widget
            mark_plugin_widget(dock.widget(), defn.plugin_id)
        self._inject_plugin_toolbar(dock, dock_id)
        self.configure_dock(dock, closable=True)
        fit_dock(dock, dock_id)
        attach_dock_help(dock, dock_id, getattr(self.window, "app_context", None))
        title = dock.windowTitle()
        if "&" in title and "&&" not in title:
            dock.setWindowTitle(title.replace("&", "&&"))      # Qt hides a single "&" in dock titles and tabs

        # 3. Object Naming for Layout Serialization
        if defn.is_singleton:
            dock.setObjectName(defn.object_name_prefix)
        else:
            dock.setObjectName(f"{defn.object_name_prefix}_{len(inst_list) + 1}")

        # 4. NATIVE Memory Cleanup (Replaces the dangerous visibility toggle)
        dock.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dock.installEventFilter(_ShutDownOnClose(dock))

        dock.resize(420, max(360, self.window.height() - 140))
        self.window.addDockWidget(defn.area, dock)
        inst_list.append(dock)
        
        # 5. Apply Theme
        if hasattr(self.window, 'theme_manager'):
            theme = self.window.theme_manager.get_theme()
            inner = dock.widget()
            if defn.plugin_id and inner:
                from gui.theme.plugin_widgets import prepare_plugin_widget
                prepare_plugin_widget(inner, defn.plugin_id, theme)
            elif dock_id == "scratchpads" and inner:
                inner.setStyleSheet(f"background-color: {theme['bg_input']}; color: {theme['text_main']}; border: none;")
            elif inner and hasattr(inner, 'update_theme'):
                inner.update_theme(theme)
            elif hasattr(dock, 'update_theme'):
                dock.update_theme(theme)

        dock.show()
        dock.raise_()
        QTimer.singleShot(0, dock, lambda d=dock, df=defn: self._arrange_right_side(d, df))
        return dock

    def _arrange_right_side(self, dock: QDockWidget, defn: DockDefinition):
        """Place a newly opened dock (see gui/managers/dock_placement.py); the name is historical."""
        if not shiboken6.isValid(dock):
            return
        layout_manager = getattr(self.window, "layout_manager", None)
        if getattr(layout_manager, "_restoring_layout", False):
            return
        self.configure_dock(dock, closable=True)
        dock.setFloating(False)
        self.placement.place(dock, defn.area)

    def get_inner_widgets(self, dock_id: str) -> list:
        return [dock.widget() for dock in self.get_instances(dock_id) if dock.widget()]

    def get_all_active_counts(self) -> dict:
        """Counts how many valid docks exist in memory, regardless of visibility."""
        counts = {}
        for dock_id in self.registry.keys():
            counts[dock_id] = len(self.get_instances(dock_id))
        return counts
        
    def _inject_plugin_toolbar(self, dock: QDockWidget, dock_id: str) -> None:
        """Inject ToolbarButtonSpecs registered for this dock_id by plugins."""
        registry = getattr(getattr(self.window, "app_context", None), "plugin_extension_registry", None)
        if not registry:
            return
        specs = registry.get_toolbar_buttons(dock_target=dock_id)
        if not specs:
            return

        inner = dock.widget()
        if not inner:
            return

        specs = sorted(specs, key=lambda s: s.position)

        # Preferred: dock exposes _plugin_toolbar_layout (a row layout)
        toolbar_layout = getattr(inner, "_plugin_toolbar_layout", None)
        if toolbar_layout is not None:
            for spec in specs:
                btn = self._make_plugin_btn(spec)
                toolbar_layout.addWidget(btn)
            return

        # Fallback: prepend a thin strip at top of the widget's main layout
        main_layout = inner.layout()
        if main_layout is None:
            return
        from PySide6.QtWidgets import QFrame
        from gui.components.flow_layout import FlowLayout, flow_policy
        strip = QFrame()
        strip.setObjectName("PluginToolbarStrip")
        strip_layout = FlowLayout(strip)          # wraps when the dock is narrow
        flow_policy(strip)
        strip_layout.setContentsMargins(6, 3, 6, 3)
        strip_layout.setSpacing(4)
        for spec in specs:
            strip_layout.addWidget(self._make_plugin_btn(spec))
        strip_layout.addStretch()
        main_layout.insertWidget(0, strip)

    @staticmethod
    def _make_plugin_btn(spec) -> "QPushButton":
        from PySide6.QtWidgets import QPushButton
        btn = with_spec(QPushButton(), spec)
        btn.setToolTip(getattr(spec, "tooltip", "") or "")
        plugin_id = getattr(spec, "plugin_id", "")
        if plugin_id:
            btn.setProperty("papyrus_plugin_id", plugin_id)
        cb = getattr(spec, "callback", None)
        if cb:
            btn.clicked.connect(cb)
        return btn

    def sweep_plugin_toolbar_buttons(self, plugin_id: str) -> None:
        """Remove injected ToolbarButtonSpec buttons tagged with plugin_id from all live docks."""
        from PySide6.QtWidgets import QPushButton
        for dock_id in list(self.instances.keys()):
            for dock in self.get_instances(dock_id):
                try:
                    if not shiboken6.isValid(dock):
                        continue
                    inner = dock.widget()
                    if inner:
                        for btn in inner.findChildren(QPushButton):
                            if btn.property("papyrus_plugin_id") == plugin_id:
                                btn.setVisible(False)
                                btn.deleteLater()
                except RuntimeError:
                    pass

    def broadcast_theme(self, theme: dict) -> None:
        """Push a theme update to all live docks and their inner widgets."""
        for dock_id in self.registry.keys():
            for dock in self.get_instances(dock_id):
                try:
                    inner = dock.widget()
                    plugin_id = dock.property("papyrus_plugin_id")
                    if inner and plugin_id:
                        from gui.theme.plugin_widgets import prepare_plugin_widget
                        prepare_plugin_widget(inner, plugin_id, theme)
                    elif inner and hasattr(inner, "update_theme"):
                        inner.update_theme(theme)
                    elif hasattr(dock, "update_theme"):
                        dock.update_theme(theme)
                except RuntimeError:
                    pass

    def shutdown_all(self) -> None:
        """Call ``shutdown()`` on every live dock widget before the app quits."""
        for dock_id in self.registry.keys():
            for inner in self.get_inner_widgets(dock_id):
                _shut_down(inner)

    def toggle_by_menu_name(self, menu_name: str, checked: bool) -> None:
        """Show or hide the first singleton dock whose menu_name matches."""
        for defn in self.registry.values():
            if defn.menu_name == menu_name:
                instances = self.get_instances(defn.id)
                if checked:
                    if instances:
                        instances[0].show()
                        instances[0].raise_()
                    else:
                        self.spawn(defn.id)
                else:
                    for dock in instances:
                        dock.hide()
                return

    def remove_plugin_docks(self, plugin_id: str) -> None:
        """Close and destroy all docks belonging to plugin_id; purge from registry."""
        for dock in self.window.findChildren(QDockWidget):
            if not shiboken6.isValid(dock):
                continue
            if dock.property("papyrus_plugin_id") == plugin_id:
                dock.close()
                dock.deleteLater()
        stale_ids = [did for did, defn in self.registry.items()
                     if getattr(defn, "plugin_id", "") == plugin_id]
        for did in stale_ids:
            self.registry.pop(did, None)
            self.instances.pop(did, None)

    def clear_all(self):
        for dock_id in self.registry.keys():
            for dock in self.get_instances(dock_id):
                dock.close()
            self.instances[dock_id].clear()
