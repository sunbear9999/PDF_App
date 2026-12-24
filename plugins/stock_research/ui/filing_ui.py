"""Qt-side filing actions and Data Dock presentation."""
from uuid import uuid4

from core.events.domains.data_dock_events import DataDockIntent, DataDockPayload
from core.models.data_dock_models import DataGridState


class FilingUI:
    def __init__(self, controller):
        self.controller = controller

    def eligible(self, source_id):
        service = self.controller.service
        if service is None:
            return False
        token = service.token
        if token != service.api.db.project_token():
            return False
        with service.api.db.project_scope(token):
            return service.extraction.eligible(source_id)

    def on_imported(self, filings):
        service = self.controller.service
        if service and filings:
            self.controller._run("Extract imported filings", service.analyze_imports, filings,
                                 done=self._import_status)

    def _import_status(self, result):
        count, children, failures = result
        if count or children:
            self.controller.notify(f"Extracted {count} filings and {children} new exhibits.",
                                   "extraction.imported", "success")
        if failures:
            self.controller.notify(f"{len(failures)} filing or exhibit operations need retry. {failures[0]}",
                                   "extraction.import_failed")

    def reparse_row(self, row):
        ids = [filing.source_id for filing in row.filings if filing.source_id]
        return self.reparse(ids, row.position.instrument.symbol)

    def reparse(self, source_ids, ticker="", *, automatic=False):
        service = self.controller.service
        if service:
            def work(task_context):
                return service.reparse_filings(list(source_ids), ticker, task_context, force=not automatic)

            def done(reports):
                if not automatic or any(report["status"] in {"parsed", "error"} for report in reports):
                    self._reparse_status(reports)

            return self.controller._run("Reparse filing signals", work, done=done)

    def _reparse_status(self, reports):
        parsed = sum(report["status"] == "parsed" for report in reports)
        pending = sum(report["status"] == "pending_text" for report in reports)
        errors = [report["message"] for report in reports if report["status"] == "error"]
        if errors:
            self.controller.notify(f"{len(errors)} filing extractions need attention. {errors[0]}",
                                   "extraction.reparse_failed")
        if pending:
            self.controller.notify(f"Reparsed {parsed} filings. Run document parsing first for {pending} sources.",
                                   "extraction.pending")
        elif parsed:
            self.controller.notify(f"Reparsed {parsed} filings from local data.", "extraction.done", "success")
        elif not errors:
            self.controller.notify("No eligible SEC or ticker-tagged sources were found.", "extraction.none", "info")

    def reparse_paths(self, paths):
        service = self.controller.service
        if service is None:
            return

        def work(task_context):
            with service.api.db.project_scope(service.token):
                records = [service.api.sources.get_by_path(path) for path in dict.fromkeys(paths) if path]
            return service.reparse_filings([row["id"] for row in records if row], "", task_context, force=False)

        def done(reports):
            if any(report["status"] in {"parsed", "error"} for report in reports):
                self._reparse_status(reports)

        self.controller._run("Check tagged filing sources", work, done=done)

    def show_tables(self, filing, open_dock):
        service = self.controller.service
        if not service or not filing.source_id:
            return

        def load(task_context):
            result = service.extraction.reparse(filing.source_id, task_context=task_context, force=False,
                                                fallback_ticker=filing.symbol, fallback_form=filing.form)
            values = result.get("tables") or service.extraction.archived_tables(filing.source_id)
            return self.table_grid(filing, values)

        def present(grid):
            if not grid.rows:
                self.controller.notify("No supported financial table was found in this filing.", "tables.empty", "info")
                return
            open_dock()
            self.controller.api.emit("data_dock_action_requested", DataDockIntent.LOAD_DATASET,
                                     DataDockPayload(dataset_state=grid))

        self.controller._run("Extract filing tables", load, done=present)

    @staticmethod
    def table_grid(filing, values):
        provenance, rows = {}, []
        for index, row in enumerate(values):
            rows.append([str(row[key]) for key in ("section", "label", "column_label", "value", "unit", "scale")]
                        + [", ".join(row["note_refs"])])
            anchor = row.get("row_anchor") or {}
            provenance[f"{index},3"] = _cell_anchor(filing.source_id, anchor)
            if row["note_anchors"]:
                provenance[f"{index},6"] = _cell_anchor(filing.source_id, row["note_anchors"][0])
        return DataGridState(str(uuid4()), f"{filing.symbol} {filing.form} · {filing.filed}",
                             headers=["Item", "Line item", "Column", "Normalized value", "Unit", "Scale", "Notes"],
                             rows=rows, cell_provenance=provenance)

    @staticmethod
    def fact_grid(instrument, values, sources):
        columns = ("metric", "concept", "value", "unit", "scale", "period_start", "period_end", "form_type",
                   "accession_number", "filed", "previous_accession")
        rows, provenance = [], {}
        for index, row in enumerate(values):
            status = "Conflicting facts" if row.get("conflicting") else "Changed in later filing" if row["restated"] else ""
            rows.append([str(row[key]) for key in columns] + [status])
            accession = row["accession_number"]
            if sources.get(accession):
                provenance[f"{index},2"] = _cell_anchor(sources[accession], {})
        return DataGridState(str(uuid4()), f"{instrument.symbol} · SEC Company Facts",
                             headers=["Metric", "Concept", "Value", "Unit", "Scale", "Period start", "Period end",
                                      "Form", "Accession", "Filed", "Prior accession", "Comparison"],
                             rows=rows, cell_provenance=provenance)


def _cell_anchor(source_id, anchor):
    return {"source_id": source_id, "artifact_id": anchor.get("artifact_id", ""),
            "source_text": anchor.get("quote", ""), "locator": anchor.get("locator", {}),
            "extraction_strategy": "SEC filing extraction"}
