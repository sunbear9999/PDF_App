"""Reading list filters: similarity, span, coverage, regions, known works, citations, years."""
from __future__ import annotations

from typing import Any, Dict

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QSlider, QSpinBox,
                               QToolButton, QVBoxLayout, QWidget)

from core.services.intelligence import similarity_defaults as defaults
from core.services.intelligence.reading_list.models import DEFAULT_REGIONS, MAX_SPAN, REGIONS

REGION_LABELS = {"body": "Body", "appendix": "Appendix", "notes": "Notes", "references": "References"}
SIMILARITY_TIP = ("How close in meaning a passage or name must be (cosine). The default "
                  f"{defaults.PASSAGE:.2f} was measured on test documents; names use {defaults.ENTITY_OFFSET:+.2f}.")
SPAN_TIP = "The longest stretch a suggested reading range may cover."
# What a similarity means with the calibrated model: below ~0.5 almost every passage counts
# (measured: "disinformation" at 0.50 matched 255 of a report's 300 closest passages).
STRICTNESS = ((0.50, "very loose: most passages count"), (0.60, "loose"), (0.70, "balanced"),
              (0.80, "strict"), (1.01, "very strict"))


def strictness(value: float) -> str:
    return next(word for limit, word in STRICTNESS if value < limit)


class ReadingListFilters(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        self.similarity = self._slider(int(defaults.MIN * 100), int(defaults.MAX * 100), int(defaults.PASSAGE * 100))
        self.similarity_label = QLabel(self)
        self.similarity_label.setWordWrap(True)
        self.similarity.setToolTip(SIMILARITY_TIP)
        form.addRow("Similarity", self._with_label(self.similarity, self.similarity_label))
        self.span = self._slider(1, MAX_SPAN, 5)
        self.span_label = QLabel(self)
        self.span.setToolTip(SPAN_TIP)
        form.addRow("Max span", self._with_label(self.span, self.span_label))
        self.min_terms = QSpinBox(self)
        self.min_terms.setRange(1, 12)
        self.min_terms.setToolTip("Only show ranges that cover at least this many different concepts.")
        form.addRow("Min concepts", self.min_terms)
        outer.addLayout(form)
        self.more = QToolButton(self)
        self.more.setText("More filters")
        self.more.setCheckable(True)
        self.more.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.more.setArrowType(Qt.ArrowType.RightArrow)
        self.more.toggled.connect(self._toggle_more)
        outer.addWidget(self.more)
        self.extra = self._build_extra()
        self.extra.setVisible(False)
        outer.addWidget(self.extra)
        self.similarity.valueChanged.connect(self._update_labels)
        self.span.valueChanged.connect(self._update_labels)
        self.unit = "pages"
        self._update_labels()

    def _slider(self, low: int, high: int, value: int) -> QSlider:
        slider = QSlider(Qt.Orientation.Horizontal, self)
        slider.setRange(low, high)
        slider.setValue(value)
        slider.valueChanged.connect(self.changed)
        return slider

    def _with_label(self, slider, label) -> QWidget:
        box = QWidget(self)
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(slider, 1)
        label.setMinimumWidth(70)
        row.addWidget(label)
        return box

    def _build_extra(self) -> QWidget:
        box = QWidget(self)
        form = QFormLayout(box)
        form.setContentsMargins(12, 0, 0, 0)
        regions = QWidget(box)
        row = QHBoxLayout(regions)
        row.setContentsMargins(0, 0, 0, 0)
        self.regions = {}
        for region in REGIONS:
            check = QCheckBox(REGION_LABELS[region], regions)
            check.setChecked(region in DEFAULT_REGIONS)
            self.regions[region] = check
            row.addWidget(check)
        form.addRow("Parts", regions)
        self.tags = QLineEdit(box)
        self.tags.setPlaceholderText("Document tags, comma-separated (all sources when empty)")
        form.addRow("Tags", self.tags)
        self.hide_known = QCheckBox("Hide works already in the project or library", box)
        self.hide_known.setToolTip("Unticked, they are listed with an “In project” or “In Zotero” badge.")
        form.addRow("", self.hide_known)
        self.min_citing = QSpinBox(box)
        self.min_citing.setRange(0, 99)
        self.min_citing.setToolTip("Only recommend works cited at least this many times in the sources in scope.")
        form.addRow("Min citations", self.min_citing)
        years = QWidget(box)
        year_row = QHBoxLayout(years)
        year_row.setContentsMargins(0, 0, 0, 0)
        self.year_from, self.year_to = QSpinBox(box), QSpinBox(box)
        for spin in (self.year_from, self.year_to):
            spin.setRange(0, 2999)
            spin.setSpecialValueText("Any")
            year_row.addWidget(spin)
        form.addRow("Years (from, to)", years)
        self.snap = QCheckBox("Keep each range inside one section", box)
        form.addRow("", self.snap)
        return box

    def _toggle_more(self, shown: bool) -> None:
        self.extra.setVisible(shown)
        self.more.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)

    def _update_labels(self, *_args) -> None:
        value = self.similarity.value() / 100
        self.similarity_label.setText(f"{value:.2f} · {strictness(value)}")
        self.span_label.setText(f"{self.span.value()} {self.unit if self.span.value() != 1 else self.unit.rstrip('s')}")

    def set_unit(self, unit: str) -> None:
        """"pages", "minutes" or "≈pages", after the sources in scope."""
        self.unit = unit
        self._update_labels()

    def values(self) -> Dict[str, Any]:
        return {"threshold": self.similarity.value() / 100, "max_span": self.span.value(),
                "min_unique_terms": self.min_terms.value(),
                "regions": [r for r, check in self.regions.items() if check.isChecked()],
                "source_tags": [t.strip() for t in self.tags.text().split(",") if t.strip()],
                "hide_known": self.hide_known.isChecked(), "min_citing_passages": self.min_citing.value(),
                "year_from": self.year_from.value() or None, "year_to": self.year_to.value() or None,
                "snap_to_section": self.snap.isChecked()}

    def set_values(self, values: Dict[str, Any]) -> None:
        self.similarity.setValue(int(round(float(values.get("threshold", defaults.PASSAGE)) * 100)))
        self.span.setValue(int(values.get("max_span") or 5))
        self.min_terms.setValue(int(values.get("min_unique_terms") or 1))
        regions = set(values.get("regions") or DEFAULT_REGIONS)
        for region, check in self.regions.items():
            check.setChecked(region in regions)
        self.tags.setText(", ".join(values.get("source_tags") or []))
        self.hide_known.setChecked(bool(values.get("hide_known")))
        self.min_citing.setValue(int(values.get("min_citing_passages") or 0))
        self.year_from.setValue(int(values.get("year_from") or 0))
        self.year_to.setValue(int(values.get("year_to") or 0))
        self.snap.setChecked(bool(values.get("snap_to_section")))
