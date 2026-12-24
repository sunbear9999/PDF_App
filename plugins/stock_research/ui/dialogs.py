"""Stock entry, ticker confirmation, and filing review dialogs."""

from datetime import date

import shiboken6
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QScrollArea, QSpinBox, QTableView, QVBoxLayout, QWidget,
)

from ..quotes import MOCK
from ..service import make_lot
from .table import ReadOnlyTable

MAX_BULK_TICKERS = 20


def button(label, tooltip, call, parent=None):
    widget = QPushButton(label, parent)
    widget.setToolTip(tooltip)
    widget.clicked.connect(call)
    return widget


def quote_text(quote):
    return f"{quote.price:,.4f} {quote.currency} · {quote.provider}" if quote else "Quote unavailable"


class AddDialog(QDialog):
    def __init__(self, controller, parent, workspace_id=None, *, bulk=False):
        super().__init__(parent)
        self.controller = controller
        self.workspace_id = workspace_id
        self.bulk = bulk
        self._choices = []
        self.setWindowTitle("Add Stocks to Watch" if bulk else "Add Stock Position")
        self.setMinimumWidth(470)
        self._build()

    def _build(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.ticker = QLineEdit(self)
        self.ticker.setPlaceholderText("AAPL, MSFT, ETN" if self.bulk else "AAPL")
        self.ticker.setMaxLength(400 if self.bulk else 20)
        self.lookup = button("Look up", "Find ticker and confirm the exchange and issuer.", self._lookup, self)
        form.addRow("Tickers" if self.bulk else "Ticker", self.ticker)
        form.addRow("", self.lookup)
        self.ticker.textChanged.connect(self._clear_matches)
        self.ticker.returnPressed.connect(self._lookup)
        layout.addLayout(form)

        self.confirmations = QWidget(self)
        self.confirm_form = QFormLayout(self.confirmations)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.confirmations)
        scroll.setMaximumHeight(225 if self.bulk else 75)
        layout.addWidget(scroll)

        self.mode = QComboBox(self)
        self.mode.addItems(["Watching", "Holding"])
        self.mode.setToolTip("Choose Holding to enter shares, purchase date, price and fees.")
        self.mode.currentIndexChanged.connect(self._holding_changed)
        self.mode.setVisible(not self.bulk)
        layout.addWidget(self.mode)
        self._build_holding(layout)
        self.quote_label = QLabel("", self)
        layout.addWidget(self.quote_label)
        self.notes = QLineEdit(self)
        self.notes.setPlaceholderText("Position notes")
        self.notes.setMaxLength(1000)
        self.notes.setVisible(not self.bulk)
        layout.addWidget(self.notes)
        self.box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.add_button = self.box.button(QDialogButtonBox.StandardButton.Ok)
        self.add_button.setText("Add")
        self.add_button.setEnabled(False)
        self.box.accepted.connect(self._submit)
        self.box.rejected.connect(self.reject)
        layout.addWidget(self.box)

    def _build_holding(self, layout):
        self.trade = QWidget(self)
        form = QFormLayout(self.trade)
        self.date = QDateEdit(QDate.currentDate(), self.trade, calendarPopup=True)
        self.date.setMaximumDate(QDate.currentDate())
        self.date.setDisplayFormat("yyyy-MM-dd")
        self.shares, self.paid, self.fees, self.currency = [QLineEdit(self.trade) for _ in range(4)]
        for field in (self.shares, self.paid, self.fees):
            field.setMaxLength(28)
        self.currency.setMaxLength(3)
        self.fees.setPlaceholderText("0")
        self.use_latest = button("Use latest quote", "Fill in the last available market price.",
                                 self._use_latest, self.trade)
        for label, widget in (("Shares", self.shares), ("Purchased", self.date), ("Price paid per share", self.paid),
                              ("Fees", self.fees), ("Currency", self.currency), ("", self.use_latest)):
            form.addRow(label, widget)
        self.trade.hide()
        layout.addWidget(self.trade)

    def _holding_changed(self, checked):
        self.trade.setVisible(bool(checked))

    def _clear_matches(self):
        self._choices.clear()
        while self.confirm_form.rowCount():
            self.confirm_form.removeRow(0)
        self.quote_label.clear()
        self.add_button.setEnabled(False)

    def _lookup(self):
        if not self.lookup.isEnabled():
            return
        ticker = self.ticker.text().strip().upper()
        symbols = list(dict.fromkeys(ticker.replace(",", " ").split())) if self.bulk else [ticker]
        if not symbols or not ticker or len(symbols) > MAX_BULK_TICKERS:
            self.controller.notify("Enter between 1 and 20 tickers.", "lookup.input")
            return
        self._clear_matches()
        self.lookup.setEnabled(False)

        def finish(result):
            if not shiboken6.isValid(self):
                return
            self.lookup.setEnabled(True)
            if self.ticker.text().strip().upper() != ticker:
                return
            self._show_matches(result)

        self.controller.lookup_many(symbols, finish, lambda: self._enable(self.lookup))

    def _enable(self, control):
        if shiboken6.isValid(self):
            control.setEnabled(True)

    def _show_matches(self, result):
        matches, notices = result
        for symbol, choices in matches:
            combo = QComboBox(self.confirmations)
            for item in choices:
                label = f"{item.company} · {item.exchange or 'Exchange unverified'}"
                if item.cik:
                    label += f" · CIK {item.cik}"
                combo.addItem(label, item)
            if len(choices) > 1:
                combo.setCurrentIndex(-1)
                combo.setPlaceholderText("Confirm an instrument")
            combo.currentIndexChanged.connect(self._selection_changed)
            self._choices.append(combo)
            self.confirm_form.addRow(symbol, combo)
        for notice in notices:
            self.controller.notify(notice, notice)
        self._selection_changed()

    def _selection_changed(self):
        all_selected = bool(self._choices) and all(combo.currentData() is not None for combo in self._choices)
        self.add_button.setEnabled(all_selected)
        if self.bulk or not all_selected:
            return
        instrument = self._choices[0].currentData()
        self.paid.clear()
        self.currency.setText(instrument.currency)
        self.currency.setReadOnly(bool(instrument.currency))
        self.quote_label.clear()

    def _use_latest(self):
        if not self._choices or self._choices[0].currentData() is None:
            return
        instrument = self._choices[0].currentData()
        self.use_latest.setEnabled(False)

        def done(state):
            if not shiboken6.isValid(self):
                return
            self.use_latest.setEnabled(True)
            if not self._choices or instrument != self._choices[0].currentData():
                return
            self.quote_label.setText(quote_text(state.quote))
            if state.quote and state.quote.provider != MOCK and not state.stale:
                self.paid.setText(str(state.quote.price))
                self.currency.setText(state.quote.currency)
            else:
                self.controller.notify("A fresh market quote is unavailable. Enter the purchase price manually.",
                                       "quote.prefill")

        self.controller.preview(instrument, done, lambda: self._enable(self.use_latest))

    def _submit(self):
        from dataclasses import replace

        entries = []
        for combo in self._choices:
            instrument = combo.currentData()
            if instrument is None:
                return
            mode = "holding" if self.mode.currentIndex() == 1 else "watching"
            trade = (self.date.date().toString("yyyy-MM-dd"), self.paid.text().strip(),
                     self.shares.text().strip(), self.fees.text().strip())
            if mode == "holding":
                try:
                    make_lot(*trade)
                    currency = self.currency.text().strip().upper()
                    if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
                        raise ValueError("Enter a three-letter currency code such as USD.")
                except ValueError as exc:
                    self.controller.notify(str(exc), "position.validation")
                    return
                instrument = replace(instrument, currency=currency)
            entries.append((instrument, mode, *trade, self.notes.text().strip() if not self.bulk else ""))
        self.add_button.setEnabled(False)
        self.controller.add(entries, self.workspace_id,
                            lambda: self.accept() if shiboken6.isValid(self) else None,
                            lambda: self._enable(self.add_button))


class FilingsDialog(QDialog):
    def __init__(self, controller, row, parent, *, open_data_dock=None):
        super().__init__(parent)
        self.controller = controller
        self.node_id = row.position.node_id
        self.open_data_dock = open_data_dock
        self.setWindowTitle(f"{row.position.instrument.symbol} SEC Filings")
        self.resize(695, 390)
        layout = QVBoxLayout(self)
        self.table = QTableView(self)
        self.model = ReadOnlyTable(("Filed", "Form", "Accession", "Status"), self.table)
        self.table.setModel(self.model)
        self.table.doubleClicked.connect(self._open)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        controls = QHBoxLayout()
        now = date.today().year
        self.start = QSpinBox(self, minimum=1994, maximum=now, value=max(1994, now - 2))
        self.end = QSpinBox(self, minimum=1994, maximum=now, value=now)
        self.forms = QLineEdit(self, placeholderText="10-K, 10-Q, 8-K, 10-K/A")
        self.forms.setToolTip("Optional exact form filters, separated by commas. Include /A for amendments.")
        controls.addWidget(QLabel("Years", self))
        controls.addWidget(self.start)
        controls.addWidget(self.end)
        controls.addWidget(self.forms)
        self.backfill = button("Backfill filings…", "Import filings in this range through Papyrus.", self._backfill, self)
        controls.addWidget(self.backfill)
        layout.addLayout(controls)
        extracts = QHBoxLayout()
        extracts.addWidget(button("Reparse filing signals", "Read tagged and cached filing sources locally.",
                                  lambda: self._extract(False), self))
        extracts.addWidget(button("Open financial tables", "Open the selected filing's tables in Data Dock.",
                                  lambda: self._extract(True), self))
        layout.addLayout(extracts)
        controller.changed.connect(self._update)
        self._update()

    def _update(self):
        row = self.controller.row(self.node_id)
        self.filings = row.filings if row else ()
        self.backfill.setEnabled(bool(row and row.position.instrument.cik))
        self.model.replace([
            (f.filed, f.form, f.accession, "Read" if f.read else "Unread" if f.source_id else "Pending import")
            for f in self.filings
        ])

    def _open(self, index):
        self.controller.open_filing(self.filings[index.row()])

    def _extract(self, tables):
        index = self.table.currentIndex()
        if not index.isValid():
            self.controller.notify("Select an imported filing.", "extraction.select_filing", "info")
            return
        filing = self.filings[index.row()]
        if not filing.source_id:
            self.controller.notify("Import the selected filing before extraction.", "extraction.import_pending", "info")
        elif tables and self.open_data_dock:
            self.controller.filing_ui.show_tables(filing, self.open_data_dock)
        elif not tables:
            self.controller.filing_ui.reparse([filing.source_id])

    def _backfill(self):
        row = self.controller.row(self.node_id)
        if not row:
            return
        lo, hi = self.start.value(), self.end.value()
        if hi < lo:
            self.controller.notify("Start year must be earlier than or equal to end year.", "filings.range")
            return
        forms = {word.strip().upper() for word in self.forms.text().split(",") if word.strip()}
        self.backfill.setEnabled(False)

        def reenable():
            if shiboken6.isValid(self):
                self.backfill.setEnabled(True)

        self.controller.backfill(row, (lo, hi), forms, reenable, reenable)
