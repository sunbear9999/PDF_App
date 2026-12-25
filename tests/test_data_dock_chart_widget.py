"""Headless (offscreen) tests for the Data Dock chart renderer.

Run with:
    QT_QPA_PLATFORM=offscreen python -m pytest tests/test_data_dock_chart_widget.py -v
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication

from core.data.chart_adapter import ChartDataAdapter
from core.models.data_dock_models import ChartConfig, DataGridState
from gui.docks.data_dock_chart import DataChartWidget

CHART_TYPES = [
    "bar", "horizontal_bar", "stacked_bar", "stacked_100_bar", "line", "area",
    "stacked_area", "scatter", "pie", "donut", "histogram", "box", "heatmap",
]


def app():
    return QApplication.instance() or QApplication([])


def state_with_blanks():
    """A grid whose second row has no numeric value in column B."""
    return DataGridState(
        dataset_id="data_1", version=1, headers=["Label", "A", "B"],
        row_headers=["1", "2", "3"],
        rows=[["x", "1", "2"], ["y", "3", ""], ["z", "5", "6"]],
    )


def config(chart_type="bar", **kwargs):
    return ChartConfig("chart_1", chart_type=chart_type, x_field="Label", y_field="A", **kwargs)


class ChartRenderingTests(unittest.TestCase):
    def setUp(self):
        app()
        self.widget = DataChartWidget()

    def render(self):
        return self.widget.render_image(QSize(400, 300))

    def test_single_series_with_blank_cells_renders(self):
        """A blank cell yields a None value; it must be skipped, not scaled."""
        target = state_with_blanks()
        self.widget.set_chart(target, config(series=[{"name": "B", "y_field": "B"}]))
        self.assertFalse(self.render().isNull())

    def test_every_chart_type_renders_with_blank_cells(self):
        target = state_with_blanks()
        series = [{"name": "A", "y_field": "A"}, {"name": "B", "y_field": "B"}]
        for chart_type in CHART_TYPES:
            with self.subTest(chart_type=chart_type):
                self.widget.set_chart(target, config(chart_type, series=series))
                self.assertFalse(self.render().isNull())

    def test_stale_selection_beyond_row_count_renders(self):
        """A selection saved against a larger dataset must not index past the rows."""
        target = state_with_blanks()
        stale = config(source_selection={"cells": [[0, 1], [7, 1], [99, 1]]})
        self.widget.set_chart(target, stale)
        self.assertEqual(ChartDataAdapter().adapt(target, stale)["row_indexes"], [0])
        self.assertFalse(self.render().isNull())

    def test_identical_values_do_not_divide_by_zero(self):
        target = DataGridState(
            dataset_id="data_2", version=1, headers=["Label", "A"],
            row_headers=["1", "2"], rows=[["x", "4"], ["y", "4"]],
        )
        self.widget.set_chart(target, config("horizontal_bar"))
        self.assertFalse(self.render().isNull())
        self.assertEqual(DataChartWidget._ratio(4.0, 4.0, 4.0), 0.0)

    def test_failing_renderer_is_reported_not_raised(self):
        class BrokenSpec:
            @staticmethod
            def renderer_factory():
                raise RuntimeError("boom")

        self.widget.set_chart(state_with_blanks(), config(), chart_spec=BrokenSpec())
        self.assertFalse(self.render().isNull())

    def test_failing_adapter_leaves_widget_usable(self):
        class BrokenAdapter:
            @staticmethod
            def adapt(state, chart_config):
                raise RuntimeError("boom")

        spec = type("Spec", (), {"data_adapter": BrokenAdapter})()
        self.widget.set_chart(state_with_blanks(), config("heatmap"), chart_spec=spec)
        self.assertEqual(self.widget.normalized, {})
        self.assertFalse(self.render().isNull())


if __name__ == "__main__":
    unittest.main()
