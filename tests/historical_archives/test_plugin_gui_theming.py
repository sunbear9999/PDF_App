from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from gui.theme.global_styles import get_global_stylesheet
from gui.theme.plugin_widgets import prepare_plugin_widget
from plugins.historical_archives.providers.iiif import IIIFManifestProvider
from plugins.historical_archives.providers.internet_archive import InternetArchiveProvider
from plugins.historical_archives.providers.loc import LibraryOfCongressProvider
from plugins.historical_archives.models import ArchiveResult
from plugins.historical_archives.ui.dock import HistoricalArchivesDock


APP = QApplication.instance() or QApplication([])


class MemoryConfig:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


class DeferredTasks:
    def run_background(self, *_args, **kwargs):
        self.callbacks = kwargs
        return SimpleNamespace(kill=lambda: None)

    def complete(self, value):
        self.callbacks["on_done"](value)

    def fail(self, message):
        self.callbacks["on_error"](message)


def _dock(config=None, project_path=None, tasks=None, sources=None):
    providers = [
        LibraryOfCongressProvider(),
        InternetArchiveProvider(),
        IIIFManifestProvider(),
    ]
    api = SimpleNamespace(
        config=config or MemoryConfig(),
        network=SimpleNamespace(is_allowed=False),
        project_manager=SimpleNamespace(project_filepath=project_path),
        tasks=tasks or DeferredTasks(),
        sources=sources or MagicMock(),
    )
    context = SimpleNamespace(plugin_historical_archives={
        "api": api,
        "coordinator": SimpleNamespace(
            providers={provider.provider_id: provider for provider in providers}
        ),
        "importer": MagicMock(),
        "repository": MagicMock(),
        "cache": MagicMock(),
    })
    return HistoricalArchivesDock(context)


def test_advanced_filters_are_hidden_not_disabled():
    dock = _dock()
    dock.show()
    APP.processEvents()
    assert dock._advanced.isHidden()
    assert dock._date_from.isEnabled()
    assert dock._source_type.isEnabled()

    QTest.mouseClick(
        dock._advanced_toggle,
        Qt.MouseButton.LeftButton,
        pos=dock._advanced_toggle.rect().center(),
    )
    APP.processEvents()
    assert dock._advanced.isVisible()
    assert dock._date_from.isEnabled()
    assert dock._source_type.isEnabled()

    dock._search_form.advanced.ensureWidgetVisible(dock._source_type)
    previous = dock._source_type.currentIndex()
    QTest.keyClick(dock._source_type, Qt.Key.Key_Down)
    assert dock._source_type.currentIndex() != previous
    dock.close()


def test_form_infers_newspaper_place_and_updates_for_iiif():
    dock = _dock()
    dock._query.setText("newspapers from Colorado")
    APP.processEvents()
    query = dock._build_query()
    assert query.original_query == "*"
    assert query.location == "Colorado"
    assert query.result_type == "newspaper"
    assert "Place: Colorado" in dock._search_form.intent.text()

    dock._search_form.archives.set_selected_values(["iiif"])
    APP.processEvents()
    assert dock._location.isHidden()
    assert "manifest URL" in dock._search_form.provider_help.text()
    dock.close()


def test_archive_dropdown_and_editable_filters_accept_pointer_input():
    dock = _dock()
    dock.show()
    dock._advanced_toggle.setChecked(True)
    APP.processEvents()

    dock._location.lineEdit().setFocus()
    QTest.keyClicks(dock._location.lineEdit(), "Colorado")
    assert dock._location.currentText() == "Colorado"

    iiif_index = dock._search_form.archives.model().index(2, 0)
    dock._search_form.archives.showPopup()
    APP.processEvents()
    item_rect = dock._search_form.archives.view().visualRect(iiif_index)
    QTest.mouseClick(
        dock._search_form.archives.view().viewport(),
        Qt.MouseButton.LeftButton,
        pos=item_rect.center(),
    )
    APP.processEvents()
    assert "iiif" in dock._search_form.selected_provider_ids()
    dock.close()


def test_results_and_every_dock_section_are_user_resizable_and_persisted():
    config = MemoryConfig()
    dock = _dock(config)
    dock.resize(760, 1100)
    dock.show()
    assert dock._tabs.currentWidget() is dock._search_tab
    assert dock._search_splitter.count() == 3
    search_before = dock._search_splitter.sizes()
    dock._search_splitter.moveSplitter(search_before[0] + 35, 1)
    APP.processEvents()
    assert dock._search_splitter.sizes() != search_before
    dock._tabs.setCurrentWidget(dock._results_tab)
    APP.processEvents()

    assert dock._tabs.count() == 2
    assert dock._tabs.tabText(0) == "Search"
    assert dock._tabs.tabText(1) == "Results and Import"
    assert dock._results_splitter.count() == 2
    assert dock._preview_splitter.count() == 3
    assert dock._table.height() >= 250
    assert all(
        dock._results_splitter.handle(index).isEnabled()
        for index in range(1, dock._results_splitter.count())
    )

    before = dock._results_splitter.sizes()
    dock._results_splitter.moveSplitter(before[0] + 45, 1)
    dock._preview_splitter.moveSplitter(80, 1)
    APP.processEvents()
    assert dock._results_splitter.sizes() != before
    QTest.qWait(300)
    assert len(config.values["dock_search_section_sizes"]) == 3
    assert len(config.values["dock_results_section_sizes"]) == 2
    assert len(config.values["dock_preview_section_sizes"]) == 3
    dock.close()


def test_import_has_visible_success_and_failure_states():
    tasks = DeferredTasks()
    sources = MagicMock()
    dock = _dock(
        project_path="/tmp/project.pdfproj", tasks=tasks, sources=sources
    )
    result = ArchiveResult(
        provider_id="loc",
        provider_record_id="record-1",
        result_type="newspaper",
        title="Readable archive result",
        persistent_url="https://www.loc.gov/item/record-1",
    )
    dock._model.reset_results([result])
    dock._tabs.setCurrentWidget(dock._results_tab)
    dock._table.selectRow(0)
    APP.processEvents()

    QTest.mouseClick(dock._import_btn, Qt.MouseButton.LeftButton)
    assert dock._import_btn.text() == "Importing…"
    assert "Starting import" in dock._import_status.text()
    assert not dock._table.isEnabled()

    tasks.complete({
        "reused": False,
        "path": "/project/assets/source.pdf",
        "warnings": [],
    })
    assert dock._import_btn.text() == "Imported"
    assert "Import complete" in dock._import_status.text()
    assert dock._import_status.property("state") == "success"
    assert dock._table.isEnabled()
    sources.open.assert_called_once_with(path="/project/assets/source.pdf")

    dock._table.clearSelection()
    dock._table.selectRow(0)
    APP.processEvents()
    QTest.mouseClick(dock._import_btn, Qt.MouseButton.LeftButton)
    tasks.fail("download rejected")
    assert dock._import_btn.text() == "Retry Import"
    assert "Import failed: download rejected" in dock._import_status.text()
    assert dock._import_status.property("state") == "error"
    dock.close()


def test_import_without_open_project_explains_why_nothing_was_added():
    dock = _dock()
    dock._model.reset_results([ArchiveResult(
        provider_id="loc",
        provider_record_id="record-1",
        result_type="newspaper",
        title="Archive result",
        persistent_url="https://www.loc.gov/item/record-1",
    )])
    dock._table.selectRow(0)
    APP.processEvents()

    QTest.mouseClick(dock._import_btn, Qt.MouseButton.LeftButton)

    assert "Open or create a Papyrus project" in dock._import_status.text()
    assert dock._import_status.property("state") == "error"
    dock.close()


def test_plugin_roots_inherit_complete_default_control_theme():
    theme = {
        "bg_main": "#101010",
        "bg_panel": "#202020",
        "bg_input": "#303030",
        "text_main": "#f0f0f0",
        "text_muted": "#a0a0a0",
        "border": "#404040",
        "accent": "#0055aa",
    }
    stylesheet = get_global_stylesheet(theme)
    for selector in (
        "papyrus_plugin_root", "QPlainTextEdit", "QSpinBox", "QTableView",
        'QLabel[state="success"]', 'QLabel[state="warning"]',
    ):
        assert selector in stylesheet
    assert "alternate-background-color: #202020" in stylesheet

    widget = QWidget()
    prepare_plugin_widget(widget, "example", theme)
    assert widget.property("papyrus_plugin_id") == "example"
    assert widget.property("papyrus_plugin_root") is True
