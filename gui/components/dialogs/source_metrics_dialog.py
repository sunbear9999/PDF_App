"""The evaluation of one source: retraction notices first, then checks on the file, then facts about
the journal, each with the dataset and date it comes from. Stays open and refreshes itself."""
from __future__ import annotations

import os
from html import escape
from typing import Any, Dict, List, Optional

from shiboken6 import isValid
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QTextEdit,
                               QVBoxLayout, QWidget)

from core.evaluation import journal_data as J
from core.evaluation import source_checks as C
from core.evaluation.identifiers import show_issn
from core.evaluation.score_record import METHOD, ScoreRecord
from core.events.domains.evaluation_events import SourceEvalEvent, SourceEvalIntent, SourceEvalPayload
from core.events.event_bus import EventBus
from gui.icons import with_icon
from gui.theme.fonts import bold_font
from gui.theme.live_style import hold_theme, themed_style

RED, AMBER, BLUE, GREY = "#b3261e", "#8a5200", "#1f5f99", "#4a4a4a"        # white text stays readable on each
RESULT_WORDS = {
    C.MET: "Yes", C.NOT_MET: "No", C.INFORMATION: "See figures", C.CITES_RETRACTED: "Cites retracted work",
    J.FOUND: "Yes", J.NOT_FOUND: "Not assessed", J.AMBIGUOUS: "Several matches", J.NO_INPUT: "Details missing",
    J.UNAVAILABLE: "Could not check", J.RETRACTED: "RETRACTED", J.REINSTATED: "Reinstated", J.UNCLEAR: "Unclear",
    J.NOTED: "Has notices", J.CLEAR: "None found"}
NOTICE_BANNERS = {J.RETRACTED: ("RETRACTED", RED), J.UNCLEAR: ("Retraction status unclear", AMBER),
                  J.REINSTATED: ("Reinstated", BLUE), J.NOTED: ("Notices about this paper", AMBER)}
NOT_LISTED = {"doaj", "core_list"}


def result_word(row: Dict[str, Any]) -> str:
    status = row.get("status") or ""
    if row.get("metric_id") in NOT_LISTED and status == J.NOT_FOUND:
        return "Not listed"
    if status in RESULT_WORDS:
        return RESULT_WORDS[status]
    points = row.get("points", 0)           # earlier results and plugin checks
    return f"{points} of {row['max_points']}" if row.get("max_points") else f"{points:+d}" if points else "—"


class SourceMetricsDialog(QDialog):
    """Open it with ``open_source_metrics``."""

    def __init__(self, pdf_path: str, service: Any, theme: Optional[Dict] = None,
                 source_intelligence_service: Any = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.WindowMaximizeButtonHint)
        self._pdf_path, self._service, self._theme = pdf_path, service, theme or {}
        self._source_intelligence_service = source_intelligence_service
        self._record: ScoreRecord = service.get_record(pdf_path) or ScoreRecord(0, method=METHOD)
        self.setWindowTitle("Source Evaluation")
        self.resize(820, 720)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._build_ui()
        themed_style(self, _style, self._theme)
        hold_theme(self, "_theme")
        self.refresh()
        self._bus = EventBus.get_instance()
        self._bus.source_eval_state_changed.connect(self._on_eval_event)

    # ------------------------------------------------------------ layout

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(8)
        title = QLabel(f"<b>{escape(os.path.basename(self._pdf_path))}</b>")
        title.setObjectName("DialogTitle")
        title.setWordWrap(True)
        root.addWidget(title)
        self._banners = QVBoxLayout()
        self._banners.setSpacing(4)
        root.addLayout(self._banners)
        self._score_lbl = QLabel()
        self._score_lbl.setObjectName("ScoreLabel")
        root.addWidget(self._score_lbl)
        self._bar = QProgressBar()
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(10)
        root.addWidget(self._bar)
        self._score_note = _note("")
        root.addWidget(self._score_note)
        root.addWidget(self._build_table(), 1)
        self._detail = QTextEdit()
        self._detail.setReadOnly(True)
        self._detail.setMinimumHeight(90)
        self._detail.setMaximumHeight(150)
        self._detail.setPlaceholderText("Click a row to read it in full.")
        self._detail.setAccessibleName("Full explanation")
        root.addWidget(self._detail)
        if self._source_intelligence_service is not None:
            root.addWidget(self._build_intelligence_panel())
        footer = QHBoxLayout()
        footer.addWidget(self._build_details_form(), 2)
        self._data_lbl = _note("")
        footer.addWidget(self._data_lbl, 3)
        root.addLayout(footer)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self._history_btn = buttons.addButton("Earlier results", QDialogButtonBox.ButtonRole.ActionRole)
        self._history_btn.clicked.connect(self._show_history)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _build_table(self) -> QTableWidget:
        self._table = table = QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["Indicator", "Result", "Explanation", "Data"])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.setWordWrap(True)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        table.setMinimumHeight(200)
        table.currentCellChanged.connect(lambda row, *_: self._show_row(row))
        return table

    def _build_details_form(self) -> QGroupBox:
        box = QGroupBox("Details used")
        form = QFormLayout(box)
        self._doi_edit, self._journal_edit, self._issn_edit = QLineEdit(), QLineEdit(), QLineEdit()
        for label, field, example in (("DOI:", self._doi_edit, "10.xxxx/…"), ("Journal:", self._journal_edit, "Full name"),
                                      ("ISSN:", self._issn_edit, "1234-5678")):
            field.setPlaceholderText(example)
            form.addRow(label, field)
        self._rescore_btn = QPushButton("Evaluate again")
        self._rescore_btn.clicked.connect(self._on_rescore_clicked)
        form.addRow(self._rescore_btn)
        return box

    def _build_intelligence_panel(self) -> QWidget:
        box = QGroupBox("Intelligence")
        layout = QVBoxLayout(box)
        self._intel_status_lbl = QLabel()
        self._intel_status_lbl.setWordWrap(True)
        layout.addWidget(self._intel_status_lbl)
        actions = QHBoxLayout()
        service = self._source_intelligence_service
        for label, run in (("Run missing", service.run_missing), ("Re-run stale", service.rerun_stale),
                           ("Delete derived data", self._delete_derived)):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, run=run: run(self._pdf_path))
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        self._refresh_intelligence_status()
        return box

    def _delete_derived(self, path: str) -> None:
        self._source_intelligence_service.delete_derived(path)
        self._refresh_intelligence_status()

    def _refresh_intelligence_status(self) -> None:
        status = self._source_intelligence_service.get_source_status(self._pdf_path)
        stages = status.get("stages", {})
        shown = ("parsed_blocks", "sections", "transcript", "embeddings", "entities", "dates", "citations", "tables")
        parts = [f"{stage.replace('_', ' ')}: {stages[stage]}" for stage in shown if stage in stages]
        self._intel_status_lbl.setText(f"Mode: {status.get('processing_mode') or 'balanced'} | "
                                       f"Artifacts: {status.get('artifact_count', 0)}\n" + " | ".join(parts))

    # ------------------------------------------------------------ content

    def refresh(self) -> None:
        self._record = record = self._service.get_record(self._pdf_path) or self._record
        reason = self._service.outdated_reason(self._pdf_path)
        self._show_banners(reason)
        old = record.method != METHOD
        self._score_lbl.setText(f"<b>Earlier score: {record.score} of 100</b>" if old
                                else f"<b>Document checks met: {record.score}%</b>")
        self._bar.setValue(max(0, min(100, record.score)))
        self._score_note.setText(
            "Made with a method Papyrus no longer uses. It is kept here for your records." if old else
            "This paper is retracted, so its checks count for nothing." if record.is_retracted else
            "Whether the file states its details, has a bibliography and has a DOI. This is not a grade for the research. "
            "The journal facts below give no points, and a journal that is not listed is not judged by that.")
        self._fill_table(record.ledger)
        self._fill_details(record.inputs)
        self._data_lbl.setText(self._data_text())
        self._history_btn.setVisible(bool(record.history))
        self._history_btn.setText(f"Earlier results ({len(record.history)})")
        self._detail.clear()

    def _show_banners(self, outdated: str) -> None:
        while self._banners.count():
            widget = self._banners.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        rows = {row.get("metric_id"): row for row in self._record.ledger}
        if self._record.status in NOTICE_BANNERS:
            head, color = NOTICE_BANNERS[self._record.status]
            text = rows.get(C.NOTICES_ID, {}).get("reasoning", "").split(". ")[0] + ". The notices are in the first row below."
            text += f" DOI checked: {self._record.inputs.get('doi')}. If that is not this document's DOI, correct it below."
            self._banners.addWidget(_banner(head, text, color))
        cited = rows.get(C.CITED_ID, {})
        if cited.get("status") == C.CITES_RETRACTED:
            self._banners.addWidget(_banner("Cites retracted work", cited.get("reasoning", ""), AMBER))
        if outdated:
            banner = _banner("Outdated", f"{outdated} Nothing changes until you choose “Evaluate again”; "
                                         "this result is then kept under “Earlier results”.", GREY)
            self._banners.addWidget(banner)

    def _fill_table(self, ledger: List[Dict]) -> None:
        self._table.setRowCount(len(ledger))
        for number, row in enumerate(ledger):
            cells = (row.get("label", ""), result_word(row), row.get("reasoning", ""), row.get("db_used") or "This file")
            for column, text in enumerate(cells):
                item = QTableWidgetItem(str(text))
                item.setToolTip(str(text))
                if column == 1:
                    item.setFont(bold_font(10))
                    if row.get("status") == J.RETRACTED:
                        item.setBackground(QColor(RED))
                        item.setForeground(QColor("white"))
                self._table.setItem(number, column, item)

    def _fill_details(self, inputs: Dict[str, Any]) -> None:
        self._doi_edit.setText(str(inputs.get("doi") or ""))
        self._journal_edit.setText(str(inputs.get("journal") or ""))
        self._issn_edit.setText(", ".join(map(show_issn, inputs.get("issns") or ())))

    def _data_text(self) -> str:
        data = self._service.data
        lines = []
        for kind in J.FILES:
            line = data.label(kind)
            if not data.info(kind):
                line += f": {data.problems.get(kind, 'cannot be read')}. Nothing was looked up in it."
            elif data.is_old(kind):
                line += ". This copy is old, so recent changes are missing."
            lines.append(line)
        return "<b>Bundled data, used offline</b><br>" + "<br>".join(lines) + "<br><i>Judge every source yourself.</i>"

    def _show_row(self, number: int) -> None:
        if 0 <= number < len(self._record.ledger):
            row = self._record.ledger[number]
            self._detail.setPlainText(f"{row.get('label', '')}: {result_word(row)}\n{row.get('reasoning', '')}\n"
                                      f"Data: {row.get('db_used') or 'this file'}")

    def _show_history(self) -> None:
        parts = []
        for earlier in reversed(self._record.history):
            method = earlier.get("score_method") or 1
            score = f"{earlier.get('source_score')} of 100 (earlier method)" if method != METHOD else f"{earlier.get('source_score')}%"
            lines = [f"{str(earlier.get('score_computed_at') or 'unknown date')[:10]}: {score}"]
            lines += [f"  {row.get('label')}: {result_word(row)}. {row.get('reasoning')}" for row in earlier.get("score_ledger") or []]
            parts.append("\n".join(lines))
        self._detail.setPlainText("\n\n".join(parts))

    # ------------------------------------------------------------ events

    def _on_rescore_clicked(self) -> None:
        self._bus.source_eval_action_requested.emit(SourceEvalIntent.RUN_EVALUATION, SourceEvalPayload(
            pdf_path=self._pdf_path, doi=self._doi_edit.text().strip() or None,
            journal=self._journal_edit.text().strip() or None, issn=self._issn_edit.text().strip() or None))

    def _on_eval_event(self, event, payload) -> None:
        if getattr(payload, "pdf_path", "") != self._pdf_path:
            return
        if event == SourceEvalEvent.EVALUATION_STARTED:
            self._rescore_btn.setEnabled(False)
            self._rescore_btn.setText("Evaluating…")
        elif event == SourceEvalEvent.EVALUATION_COMPLETE:
            self._rescore_btn.setEnabled(True)
            self._rescore_btn.setText("Evaluate again")
            self.refresh()
            if payload.error:
                self._detail.setPlainText(f"The evaluation failed, so the earlier result is still shown: {payload.error}")


def open_source_metrics(ctx: Any, pdf_path: str, parent: QWidget, **options: Any) -> None:
    """Show a source's evaluation; when there is none yet, make it first."""
    service = getattr(ctx, "source_evaluation_service", None)
    if service is None:
        return
    if service.get_record(pdf_path) is not None:
        _show(ctx, service, pdf_path, parent, options)
        return
    bus = EventBus.get_instance()

    def when_done(event, payload) -> None:
        if event != SourceEvalEvent.EVALUATION_COMPLETE or getattr(payload, "pdf_path", "") != pdf_path:
            return
        bus.source_eval_state_changed.disconnect(when_done)
        if isValid(parent) and service.get_record(pdf_path) is not None:       # the window that asked may be closed by now
            _show(ctx, service, pdf_path, parent, options)

    bus.source_eval_state_changed.connect(when_done)
    bus.status_message_requested.emit("Evaluating the source. Please wait.", 4000)
    bus.source_eval_action_requested.emit(SourceEvalIntent.RUN_EVALUATION, SourceEvalPayload(pdf_path=pdf_path))


def _show(ctx: Any, service: Any, pdf_path: str, parent: QWidget, options: Dict[str, Any]) -> None:
    from gui.managers.dialog_manager import get_for_widget
    from gui.utils.window_fit import fit_to_screen
    themes = getattr(ctx, "theme_manager", None)
    dialog = SourceMetricsDialog(pdf_path, service, themes.get_theme() if themes else None, parent=parent, **options)
    manager = get_for_widget(parent)
    if manager:
        manager.show_instance(dialog)
    else:
        fit_to_screen(dialog).show()


def _note(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("Note")
    label.setWordWrap(True)
    return label


def _banner(head: str, text: str, color: str) -> QFrame:
    frame = QFrame()
    frame.setObjectName("Banner")
    frame.setStyleSheet(f"QFrame#Banner {{ background: {color}; border-radius: 6px; }} QLabel {{ color: white; }}")
    row = QHBoxLayout(frame)
    row.addWidget(with_icon(QLabel(), "info" if color in (BLUE, GREY) else "warning", color="#ffffff"), 0, Qt.AlignmentFlag.AlignTop)
    label = QLabel(f"<b>{head}</b><br>{escape(text)}")
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    row.addWidget(label, 1)
    return frame


def _style(theme: Dict[str, str]) -> str:
    if not theme:
        return ""
    text, second = theme.get("text_main", "#ffffff"), theme.get("text_secondary", "#aaaaaa")
    panel, field, border = theme.get("bg_panel", "#2b2b2b"), theme.get("bg_input", "#3a3a3a"), theme.get("border", "#555555")
    accent = theme.get("accent", "#4a90d9")
    return f"""
        QDialog {{ background-color: {panel}; color: {text}; }}
        QLabel {{ color: {text}; }}
        QLabel#DialogTitle {{ font-size: 16px; }}
        QLabel#ScoreLabel {{ font-size: 15px; }}
        QLabel#Note {{ color: {second}; font-size: 12px; }}
        QGroupBox {{ border: 1px solid {border}; border-radius: 6px; margin-top: 8px; color: {text}; font-weight: bold; }}
        QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; }}
        QLineEdit, QTextEdit, QTableWidget {{ background-color: {field}; color: {text}; border: 1px solid {border};
            border-radius: 4px; gridline-color: {border}; }}
        QLineEdit {{ padding: 5px; }}
        QTableWidget::item:alternate {{ background-color: {theme.get('bg_main', '#252525')}; }}
        QTableWidget::item:selected {{ background-color: {accent}; color: #ffffff; }}
        QHeaderView::section {{ background-color: {panel}; color: {text}; padding: 5px; border: 1px solid {border};
            font-weight: bold; }}
        QProgressBar {{ border: 1px solid {border}; border-radius: 5px; background-color: {field}; }}
        QProgressBar::chunk {{ background-color: {accent}; border-radius: 5px; }}
    """
