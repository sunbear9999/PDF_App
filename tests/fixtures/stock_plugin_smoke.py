"""Isolated desktop smoke test used by test_stock_research.py."""

import faulthandler
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel, QLineEdit, QWidget
from core.db.document_db import DocumentDB
from core.events.domains.project_events import ProjectEvent, ProjectEventPayload
from core.papyrus_core import PapyrusCore
from gui.main_window import MainWindow

faulthandler.dump_traceback_later(35, exit=True)
app = QApplication([])
folder = Path(sys.argv[1])
QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, str(folder / "settings"))
ensure_defaults = DocumentDB.ensure_default_templates

def isolated_templates(db):
    db.manager.templates_path = str(folder / "templates.json")
    ensure_defaults(db)

def wait(condition):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return
        time.sleep(.015)
    raise AssertionError("Condition timed out.")

with patch("core.llm_manager.OllamaProvider._start_server"), patch("core.papyrus_core.AISetupService.startup_check"), patch.object(DocumentDB, "ensure_default_templates", isolated_templates):
    core = PapyrusCore(str(folder))
    with patch("gui.components.video_player.QMediaPlayer", None), patch.object(MainWindow, "_run_startup_sequence"), patch.object(MainWindow, "show_help_window"):
        window = MainWindow(core)
    p, api = next((p, api) for p, api in core._loaded_plugins if p.plugin_id == "stock_research")
    core.project_manager.create_project(str(folder / "stock.pdfproj"))
    core.bus.project_loaded.emit(ProjectEvent.LOADED, ProjectEventPayload())
    dock = window.dock_manager.spawn("stock_portfolio").widget()
    workspace = dock.ensure_workspace().widget()
    wait(lambda: p.controller.service is not None)
    context = type("Context", (), {"payload": {"workspace_id": workspace.current_workspace_id, "app_context": window.app_context, "parent": workspace}})()
    action = window.app_context.action_registry.get("stock.add_position")
    action.callback(context)
    dialog = next(iter(p.controller._dialogs))
    dialog.ticker.setText("ACME")
    dialog.lookup.click()
    wait(lambda: dialog.add_button.isEnabled())
    original_show = QWidget.show
    toplevel_watch = []

    def spy(widget):
        if widget.isWindow() and widget.parent() is None and widget.graphicsProxyWidget() is None:
            toplevel_watch.append(type(widget).__name__)
        return original_show(widget)

    with patch.object(QWidget, "show", spy):
        dialog.add_button.click()
        wait(lambda: bool(p.controller.rows))
    assert toplevel_watch == []
    row = p.controller.rows[0]
    node = workspace.nodes[row.position.node_id]
    assert node.node_type_id == "stock_position"
    assert node.proxy_custom_ui.widget().details.text().find("WATCHING") >= 0
    node.proxy_custom_ui.widget().chart.click()
    wait(lambda: any(getattr(d, "plot", None) and d.plot.points for d in p.controller._dialogs))
    chart = next(d for d in p.controller._dialogs if getattr(d, "plot", None))
    assert not chart.plot.grab().isNull()
    assert any(point.is_close for point in chart.plot.points)
    assert row.state.quote.provider == "mock/offline"
    assert window.app_context.action_registry.get("stock.import_edgar").parameter_schema["required"] == ["node_id"]
    assert core.project_manager.load_project(str(folder / "stock.pdfproj"))
    core.bus.project_loaded.emit(ProjectEvent.LOADED, ProjectEventPayload())
    wait(lambda: bool(p.controller.rows))
    assert p.controller.rows[0].position.id == row.position.id
    from core.plugins.plugin_loader import reload_plugin
    assert reload_plugin(core, "stock_research")
    reloaded = next(plugin for plugin, _ in core._loaded_plugins if plugin.plugin_id == "stock_research")
    assert reloaded is not p and reloaded.context is window.app_context
    wait(lambda: bool(reloaded.controller.rows))
    assert reloaded.controller.rows[0].position.id == row.position.id
    dock = window.dock_manager.spawn("stock_portfolio").widget()
    assert dock.controller is reloaded.controller
    active_api = next(plugin_api for plugin, plugin_api in core._loaded_plugins if plugin is reloaded)
    window.top_toolbar._open_plugin_settings(reloaded, active_api)
    settings = next(dialog for dialog in window.findChildren(QDialog)
                    if dialog.windowTitle().startswith("Settings — Stock Research"))
    key = next(line for line in settings.findChildren(QLineEdit)
               if line.echoMode() == QLineEdit.EchoMode.Password)
    assert any("https://twelvedata.com/apikey" in label.text() and label.openExternalLinks()
               for label in settings.findChildren(QLabel))
    assert any("contact you" in label.text() and "www.sec.gov" in label.text()
               for label in settings.findChildren(QLabel))
    key.setText("fixture-user-key")
    settings.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
    assert active_api.config.get("twelve_data_key") == "fixture-user-key"
    wait(lambda: reloaded.controller.service and reloaded.controller.service.quotes.provider.name == "Twelve Data")
    print("Stock plugin UI smoke passed", flush=True)
    core._unload_plugins()
    window.deleteLater()
    app.processEvents()
os._exit(0)
