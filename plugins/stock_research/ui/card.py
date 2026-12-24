"""Embedded stock workspace card."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .chart import PriceChart
from .dialogs import button, quote_text


def amount(value, currency=""):
    if value is None:
        return "—"
    precision = 4 if value and abs(value) < 1 else 2
    return f"{value:,.{precision}f}{' ' + currency if currency else ''}"


def percent(value):
    return "—" if value is None else f"{value:+.2f}%"


def freshness(state):
    if state.quote is None:
        return "Offline · no quote" if state.offline else "No quote"
    labels = [label for label, active in (("Offline", state.offline), ("Stale", state.stale)) if active]
    return " · ".join(labels) if labels else "Current"


class StockCard(QWidget):
    def __init__(self, controller, node_id, manager_for):
        super().__init__()
        self.controller = controller
        self.node_id = node_id
        self.manager_for = manager_for
        layout = QVBoxLayout(self)
        self.details = QLabel(self)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setWordWrap(True)
        self.details.setMinimumHeight(105)
        layout.addWidget(self.details)
        bar = QHBoxLayout()
        self.refresh = button("Refresh", "Update the shared quote cache.", self._refresh, self)
        self.chart = button("Price chart", "Open price history and source-linked filing markers.", self._chart, self)
        bar.addWidget(self.refresh)
        bar.addWidget(self.chart)
        layout.addLayout(bar)
        controller.changed.connect(self._update)
        self._update()

    def _update(self):
        row = self.controller.row(self.node_id)
        self.refresh.setEnabled(row is not None)
        self.chart.setEnabled(row is not None)
        self.details.setText(card_text(row) if row else "Stock position is loading or unavailable.")

    def _refresh(self):
        row = self.controller.row(self.node_id)
        if row:
            self.controller.refresh([row])

    def _chart(self):
        row = self.controller.row(self.node_id)
        if not row:
            return
        manager, parent = self.manager_for()
        dialog = ChartDialog(self.controller, row, parent)
        self.controller.track_dialog(manager, dialog)


class ChartDialog(QDialog):
    def __init__(self, controller, row, parent):
        super().__init__(parent)
        self.controller = controller
        self.node_id = row.position.node_id
        self._revision = 0
        self.setWindowTitle(f"{row.position.instrument.symbol} Price History")
        self.resize(680, 300)
        layout = QVBoxLayout(self)
        self.plot = PriceChart(controller.open_filing, self)
        layout.addWidget(self.plot)
        layout.addWidget(QLabel("Daily closes · quote observations · purchase dates · filing dates", self))
        controller.changed.connect(self._update)
        self._update()

    def _update(self):
        import shiboken6

        row = self.controller.row(self.node_id)
        if row:
            self._revision += 1
            revision = self._revision

            def done(points):
                if shiboken6.isValid(self) and revision == self._revision:
                    self.plot.set_series(points, row.lots, row.filings)

            self.controller.chart(row, done)


def card_text(row):
    pos, state, stats = row.position, row.state, row.metrics
    currency = pos.instrument.currency
    stamp = state.quote.observed_at.strftime("%Y-%m-%d %H:%M UTC") if state.quote else ""
    top = [f"{pos.instrument.symbol} · {pos.instrument.company} · {pos.mode.upper()}",
           f"{quote_text(state.quote)} · {freshness(state)}", stamp]
    if pos.added_price is not None:
        top.append(f"At add {amount(pos.added_price, pos.added_currency)} · {pos.added_provider}")
    if pos.mode == "watching":
        top.append(f"Since added {amount(stats.per_share, pos.added_currency)} per share · {percent(stats.percent)}")
    else:
        top += [f"{amount(stats.shares)} shares · Cost {amount(stats.basis, currency)}",
                f"Value {amount(stats.value, currency)} · Gain {amount(stats.change, currency)} ({percent(stats.percent)})",
                f"Gain per share {amount(stats.per_share, currency)}"]
    return "\n".join(line for line in top if line)
