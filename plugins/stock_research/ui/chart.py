"""Palette-aware price plot. Numeric values become floats only for painting."""

from datetime import datetime, timezone

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import QWidget


def _day(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp()


class PriceChart(QWidget):
    def __init__(self, open_filing, parent=None):
        super().__init__(parent)
        self.open_filing = open_filing
        self.points = ()
        self.lots = ()
        self.filings = ()
        self._targets = []
        self.setMinimumHeight(180)
        self.setToolTip("Solid line: daily closes. Dots: quote observations. Dashed lines: purchases. "
                        "Dotted lines: imported filings. Click a filing line to open its source.")

    def set_series(self, points, lots, filings):
        self.points, self.lots, self.filings = points, lots, filings
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            self._paint(painter)
        finally:
            painter.end()

    def _paint(self, painter):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        text = palette.color(QPalette.ColorRole.Text)
        accent = palette.color(QPalette.ColorRole.Highlight)
        painter.fillRect(self.rect(), palette.brush(QPalette.ColorRole.Base))
        painter.setPen(text)
        area = QRectF(self.rect()).adjusted(55, 16, -15, -31)
        self._targets.clear()
        if not self.points:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No price observations")
            return
        first, last = self.points[0].observed_at.timestamp(), self.points[-1].observed_at.timestamp()
        if last - first < 86400:
            first, last = first - 43200, last + 43200
        low = min(point.price for point in self.points)
        high = max(point.price for point in self.points)

        def x(stamp):
            return area.left() + (stamp - first) / (last - first) * area.width()

        def y(price):
            return area.bottom() - (float((price - low) / (high - low)) if high != low else 0.5) * area.height()

        painter.drawRect(area)
        painter.drawText(4, int(area.top() + 8), f"{high:,.2f}")
        painter.drawText(4, int(area.bottom()), f"{low:,.2f}")
        painter.drawText(int(area.left()), self.height() - 10, self.points[0].observed_at.date().isoformat())
        painter.drawText(int(area.right() - 76), self.height() - 10, self.points[-1].observed_at.date().isoformat())
        self._draw_prices(painter, x, y, accent, text)
        self._draw_markers(painter, x, first, last, area, accent, text)

    def _draw_prices(self, painter, x, y, accent, text):
        closes = QPainterPath()
        for quote in self.points:
            point = QPointF(x(quote.observed_at.timestamp()), y(quote.price))
            if quote.is_close:
                if closes.elementCount() == 0:
                    closes.moveTo(point)
                else:
                    closes.lineTo(point)
                painter.setPen(QPen(accent, 3))
                painter.drawPoint(point)
            else:
                painter.setPen(QPen(QBrush(text), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawPoint(point)
        painter.setPen(QPen(accent, 2))
        painter.drawPath(closes)

    def _draw_markers(self, painter, x, first, last, area, accent, text):
        def line(stamp, pen):
            if first <= stamp <= last:
                at = x(stamp)
                painter.setPen(pen)
                painter.drawLine(QPointF(at, area.top()), QPointF(at, area.bottom()))
                return at
            return None

        for lot in self.lots:
            line(_day(lot.date), QPen(accent, 1, Qt.PenStyle.DashLine))
        for filing in self.filings:
            if filing.source_id:
                at = line(_day(filing.filed), QPen(text, 1, Qt.PenStyle.DotLine))
                if at is not None:
                    self._targets.append((at, filing))

    def mousePressEvent(self, event):
        x = event.position().x()
        nearest = min(self._targets, key=lambda marker: abs(marker[0] - x), default=None)
        if nearest and abs(nearest[0] - x) <= 6:
            self.open_filing(nearest[1])
            event.accept()
        else:
            super().mousePressEvent(event)
