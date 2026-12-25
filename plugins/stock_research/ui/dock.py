"""Stock portfolio and watchlist dock."""

from collections import defaultdict

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QTableView, QVBoxLayout, QWidget
from gui.components.flow_layout import FlowLayout

from ..models import ZERO, percentage
from .card import ChartDialog, amount, freshness, percent
from .dialogs import AddDialog, FilingsDialog, button
from .table import ReadOnlyTable

HEADERS = ("Ticker", "Mode", "Allocation", "Cost basis", "Market value",
           "Unrealized gain", "Gain %", "Freshness", "Unread")


class PortfolioDock(QWidget):
    def __init__(self, app_context):
        super().__init__()
        self.context = app_context
        self.controller = app_context.plugin_stock_research
        self.rows = ()
        self._build()
        self.controller.changed.connect(self._update)
        self._update()

    def _build(self):
        layout = QVBoxLayout(self)
        top = FlowLayout()                 # both rows wrap when the dock is narrow
        self.filter = QComboBox(self)
        self.filter.addItems(["All positions", "Holdings", "Watchlist"])
        self.filter.currentIndexChanged.connect(self._update)
        top.addWidget(self.filter)
        for label, help_text, call in (
            ("Add Stock", "Add a holding or watch position.", self.add_stock),
            ("Add Tickers (Bulk)", "Confirm several tickers and add watch positions.", self.add_bulk),
            ("Refresh Visible", "Refresh positions matching this filter.", self.refresh_visible),
            ("Refresh All", "Refresh every unique instrument in the project.", self.refresh_all),
        ):
            top.addWidget(button(label, help_text, call, self))
        layout.addLayout(top)

        self.table = QTableView(self)
        self.model = ReadOnlyTable(HEADERS, self.table)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.clicked.connect(lambda _: self._focus())
        self.table.activated.connect(lambda _: self._focus())
        self.table.selectionModel().selectionChanged.connect(self._update_controls)
        layout.addWidget(self.table)

        bar = FlowLayout()
        self.filings_button = button("Filings", "Browse, open and backfill SEC filings.", self.filings, self)
        self.todo_button = button("Earnings Triage", "Send unread filings and a research checklist to To-do.",
                                  self.todo, self)
        self.facts_button = button("SEC Facts", "Open source-linked XBRL metrics in the Data Dock.", self.facts, self)
        for widget in (self.filings_button, self.todo_button, self.facts_button):
            bar.addWidget(widget)
        layout.addLayout(bar)

    def selected(self):
        index = self.table.currentIndex()
        return self.rows[index.row()] if index.isValid() and index.row() < len(self.rows) else None

    def _update(self):
        old = self.selected()
        mode = ("", "holding", "watching")[self.filter.currentIndex()]
        all_rows = self.controller.rows
        self.rows = tuple(row for row in all_rows if not mode or row.position.mode == mode)
        totals, incomplete = allocation_totals(all_rows)
        self.model.replace([table_values(row, totals, incomplete) for row in self.rows])
        for index, row in enumerate(self.rows):
            if old and row.position.node_id == old.position.node_id:
                self.table.selectRow(index)
                break
        self._update_controls()

    def _update_controls(self, *_):
        row = self.selected()
        self.filings_button.setEnabled(bool(row))
        self.facts_button.setEnabled(bool(row and row.position.instrument.cik))
        self.todo_button.setEnabled(bool(row))

    def _focus(self):
        row = self.selected()
        if row:
            self.ensure_workspace()
            self.controller.focus(row)

    def ensure_workspace(self):
        manager = self.context.dock_manager
        current = manager.get_instances("workspaces")
        if current:
            if not any(dock.isVisible() for dock in current):
                current[0].show()
                current[0].raise_()
                return current[0]
            return next(dock for dock in current if dock.isVisible())
        return manager.spawn("workspaces")

    def _add(self, *, bulk=False):
        if not self.controller.service:
            self.controller.notify("Open a project to add stocks.", "project")
            return
        self.ensure_workspace()
        dialog = AddDialog(self.controller, self, bulk=bulk)
        self.controller.track_dialog(self.context.dialog_manager, dialog)

    def add_stock(self):
        self._add()

    def add_bulk(self):
        self._add(bulk=True)

    def refresh_visible(self):
        self.controller.refresh(self.rows)

    def refresh_all(self):
        self.controller.refresh(self.controller.rows)

    def refresh_selected(self):
        row = self.selected()
        if row:
            self.controller.refresh([row])

    def chart_selected(self):
        row = self.selected()
        if row:
            self.controller.track_dialog(self.context.dialog_manager, ChartDialog(self.controller, row, self))

    def filings(self):
        row = self.selected()
        if row:
            dialog = FilingsDialog(self.controller, row, self, open_data_dock=self._open_data_dock)
            self.controller.track_dialog(self.context.dialog_manager, dialog)

    def extract_filings(self):
        row = self.selected()
        if row:
            self.controller.filing_ui.reparse_row(row)

    def _open_data_dock(self):
        return self.context.dock_manager.spawn("data_dock")

    def todo(self):
        row = self.selected()
        if row:
            self.controller.todo(row)

    def facts(self):
        row = self.selected()
        if row:
            self.controller.show_facts(row, self._open_data_dock)


def allocation_totals(rows):
    totals, incomplete = defaultdict(lambda: ZERO), set()
    for row in rows:
        if row.position.mode != "holding":
            continue
        currency = row.position.instrument.currency
        if row.metrics.value is None:
            incomplete.add(currency)
        else:
            totals[currency] += row.metrics.value
    return totals, incomplete


def table_values(row, totals, incomplete):
    pos, stats = row.position, row.metrics
    currency = pos.instrument.currency
    allocation = None
    if stats.value is not None and currency not in incomplete:
        allocation = percentage(stats.value, totals[currency])
    ticker = pos.instrument.symbol + (f" · {pos.instrument.exchange}" if pos.instrument.exchange else "")
    return (ticker, pos.mode.title(), percent(allocation), amount(stats.basis, currency),
            amount(stats.value, currency), amount(stats.change, currency), percent(stats.percent),
            freshness(row.state), str(sum(f.source_id != "" and not f.read for f in row.filings)))
