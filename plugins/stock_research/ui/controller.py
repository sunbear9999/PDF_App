"""Qt-side orchestration for stock widgets and cancellable background services."""

import os
from collections import defaultdict

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

from core.events.domains.data_dock_events import DataDockIntent, DataDockPayload
from core.events.domains.metadata_events import TagIntent
from core.events.domains.workspace_events import WorkspaceIntent, WorkspacePayload

from ..service import PortfolioService
from .filing_ui import FilingUI

NODE_TYPE = "stock_position"
ENTITY = "entity.stock_position"
EVIDENCE = "relation.stock.filing_evidence"


class Controller(QObject):
    changed = Signal()

    def __init__(self, api):
        super().__init__()
        self.api = api
        self.service = None
        self.rows = ()
        self.enabled = True
        self._snapshot_timer = QTimer(self, singleShot=True, interval=45)
        self._snapshot_timer.timeout.connect(self._snapshot)
        self._pending_starters = set()
        self._refresh_pending = set()
        self._snapshot_revision = 0
        self._dialogs = set()
        self.filing_ui = FilingUI(self)

    def opened(self):
        token = self.api.db.project_token()
        if token is None:
            return
        self._pending_starters.clear()
        self._refresh_pending.clear()
        self.service = PortfolioService(self.api, token, self._settings())
        self.rows = ()
        self._run("Load stock portfolio", self.service.initialize, done=lambda _: self.request_snapshot())

    def _settings(self):
        config = self.api.config
        palette = QApplication.palette()
        return {"key": str(config.get("twelve_data_key", os.getenv("TWELVEDATA_API_KEY", ""))).strip(),
                "ttl": int(config.get("quote_ttl_seconds", 300)),
                "user_agent": str(config.get("sec_user_agent", "")),
                "tag_color": palette.color(QPalette.ColorRole.Highlight).name()}

    def on_source_added(self, _event, payload):
        context = getattr(payload, "context", {}) or {}
        tags = context.get("tag_ids") or (context.get("processing_selection") or {}).get("tag_ids")
        source_id = getattr(payload, "source_id", None)
        service = self.service
        if tags and source_id and service is not None:
            QTimer.singleShot(0, self, lambda: self.service is service
                              and self.filing_ui.reparse([source_id], automatic=True))

    def on_tag_action(self, intent, payload):
        if (intent == TagIntent.UPDATE_ASSIGNMENTS and payload.target_type
                and payload.target_type != "node" and payload.assign_tags):
            paths = [payload.target_id]
        elif intent == TagIntent.MASS_ASSIGN:
            paths = payload.assign_docs or []
        else:
            return
        service = self.service
        if paths and service is not None:
            QTimer.singleShot(0, self, lambda: self.service is service and self.filing_ui.reparse_paths(paths))

    def closed(self):
        self.service = None
        self.rows = ()
        self._pending_starters.clear()
        self._refresh_pending.clear()
        self._snapshot_timer.stop()
        for dialog in list(self._dialogs):
            dialog.reject()
        self.changed.emit()

    def notify(self, text, key, level="warning"):
        self.api.notify(text, level, key=key)

    def _run(self, label, function, *args, done=None, failed=None):
        service = self.service
        if service is None or not self.enabled:
            self.notify("Open a project to use Stock Research.", "project")
            return

        def active():
            return self.enabled and self.service is service and service.token == self.api.db.project_token()

        def finish(value):
            if active() and done:
                done(value)

        def error(message):
            if active():
                if failed:
                    failed()
                self.notify(message, label)

        return self.api.tasks.run_background(function, *args, job_name=label, on_done=finish,
                                             on_error=error, pass_task_context=True)

    def track_dialog(self, manager, dialog):
        if manager is None:
            dialog.deleteLater()
            self.notify("Open the dialog from the Papyrus workspace or portfolio dock.", "dialog")
            return
        self._dialogs.add(dialog)
        dialog.finished.connect(lambda _result: self._dialogs.discard(dialog))
        dialog.destroyed.connect(lambda _: self._dialogs.discard(dialog))
        manager.show_instance(dialog)

    def request_snapshot(self, *_):
        if self.service is not None and self.enabled:
            self._snapshot_timer.start()

    def _snapshot(self):
        self._snapshot_revision += 1
        revision = self._snapshot_revision

        def done(rows):
            if revision == self._snapshot_revision:
                self._updated(rows)

        self._run("Read stock portfolio", self.service.snapshot, done=done)

    def _updated(self, rows):
        self.rows = rows
        self.changed.emit()
        pending = self._pending_starters
        instruments = {}
        for row in rows:
            pos = row.position
            if pos.node_id not in pending:
                continue
            pending.discard(pos.node_id)
            inst = pos.instrument
            if inst.cik and self.service.sec_enabled:
                instruments.setdefault(inst.cik, inst)
        if instruments:
            self._run("Import starter SEC filings", self.service.starters, list(instruments.values()),
                      done=self._starters_done)

    def _starters_done(self, results):
        for instrument, result in results:
            self._filings_done(instrument, result)

    def row(self, node_id):
        return next((row for row in self.rows if row.position.node_id == node_id), None)

    def lookup_many(self, symbols, done, failed):
        service = self.service
        if service is None:
            failed()
            return

        def fetch(task_context):
            matches, notices = [], set()
            for symbol in symbols:
                task_context.raise_if_cancelled()
                choices, warnings = service.lookup(symbol, task_context)
                matches.append((symbol, choices))
                notices.update(warnings)
            return matches, sorted(notices)

        self._run("Look up tickers", fetch, done=done, failed=failed)

    def preview(self, instrument, done, failed):
        if self.service:
            self._run("Get initial quote", self.service.preview, instrument, done=done, failed=failed)

    def add(self, entries, workspace_id=None, done=None, failed=None):
        if self.service:
            self._run("Add stock positions", self.service.add, entries,
                      done=lambda positions: self._positions_added(positions, workspace_id, done), failed=failed)

    def _positions_added(self, positions, workspace_id, done):
        entities = []
        for position in positions:
            self._pending_starters.add(position.node_id)
            entities.append({"id": position.node_id, "type": ENTITY, "node_type_id": NODE_TYPE,
                             "title": position.instrument.symbol, "width": 365,
                             "position_node_id": position.node_id})
        if entities:
            self.api.import_workspace_graph({"entities": entities}, workspace_id=workspace_id)
            self.request_snapshot()
        if done:
            done()

    def refresh(self, rows):
        instruments = {row.position.instrument.key: row.position.instrument for row in rows}
        available = instruments.keys() - self._refresh_pending
        if not self.service or not available:
            return
        self._refresh_pending.update(available)

        def finish(failures):
            clear()
            self.request_snapshot()
            if failures:
                self.notify(f"Quote refresh unavailable for {', '.join(failures)}. Cached prices were kept.",
                            "refresh.failed")

        def clear():
            self._refresh_pending.difference_update(available)

        self._run("Refresh stock prices", self.service.refresh, [instruments[key] for key in available],
                  done=finish, failed=clear)

    def focus(self, row):
        self.api.emit("workspace_action_requested", WorkspaceIntent.NODE_FOCUS,
                      WorkspacePayload(node_id=row.position.node_id, extra={"workspace_id": row.workspace_id}))

    def backfill(self, row, years=None, forms=(), done=None, failed=None):
        if not self.service:
            return
        inst = row.position.instrument

        def finish(result):
            self._filings_done(inst, result, explicit=True)
            if done:
                done()

        self._run("Import SEC filings", self.service.filings, inst, years, forms, done=finish, failed=failed)

    def _filings_done(self, instrument, result, explicit=False):
        imported, failures, capped = result
        self._link_filings(instrument, imported)
        self.request_snapshot()
        self.filing_ui.on_imported([filing for filing, _ in imported])
        if failures:
            detail = failures[0][1]
            self.notify(f"{len(failures)} filing imports failed. {detail}", "filings.failed")
        if capped:
            self.notify("This run reached 150 downloads. Repeat the range or narrow it to continue.", "filings.limit")
        if imported:
            self.notify(f"{len(imported)} SEC filings available for {instrument.symbol}.",
                        f"filings.ready.{instrument.symbol}", "success")
        elif explicit and not failures:
            self.notify(f"No matching filings for {instrument.symbol}.", "filings.empty", "info")

    def _link_filings(self, instrument, imported):
        boards = defaultdict(list)
        for row in self.rows:
            if row.position.instrument.cik == instrument.cik:
                boards[row.workspace_id].append(row.position.node_id)
        for board, node_ids in boards.items():
            entities, relations = [], []
            for filing, path in imported:
                target = f"stock-filing:{board}:{filing.accession}"
                entities.append({"id": target, "type": "entity.source", "node_type_id": "workspace.node.text",
                                 "title": f"{filing.form} · {filing.filed}", "pdf_path": path,
                                 "source_id": filing.source_id, "url": filing.url})
                for node_id in node_ids:
                    relations.append({"id": f"{node_id}:filing:{filing.accession}", "source": node_id,
                                      "target": target, "type": EVIDENCE, "label": "Filing evidence"})
            if entities:
                self.api.import_workspace_graph({"entities": entities, "relations": relations}, workspace_id=board)

    def chart(self, row, done):
        if self.service:
            self._run("Read stock price chart", self.service.chart, row, done=done)

    def open_filing(self, filing):
        if self.service and filing.source_id:
            self.api.sources.open(source_id=filing.source_id)
            self._run("Mark SEC filing read", self.service.read_filing, filing.accession,
                      done=lambda _: self.request_snapshot())

    def todo(self, row):
        if self.service:
            self._run("Add Earnings Triage to To-do", self.service.add_todo, row,
                      done=lambda _: self.notify("Earnings Triage is available in To-do.", "todo.added", "success"))

    def show_facts(self, row, open_dock):
        service = self.service
        if not service:
            return
        inst = row.position.instrument

        def fetch(task_context):
            document = service.extraction.facts(inst.cik, task_context=task_context, fetch=True)
            sources = {filing.accession: filing.source_id for filing in service.repo.filings(inst.cik)}
            return self.filing_ui.fact_grid(inst, document, sources)

        def present(grid):
            open_dock()
            self.api.emit("data_dock_action_requested", DataDockIntent.LOAD_DATASET,
                          DataDockPayload(dataset_state=grid))

        self._run("Read SEC Company Facts", fetch, done=present)
