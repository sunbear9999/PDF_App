"""Evaluate documents, keep the results on their sources and say when they are out of date.

A new document is evaluated once its extraction is complete. Any later evaluation is asked for by
the user, except after an edit of a citation record, which refreshes a result that is still current.
Outdated results stay as they are until the user asks to recalculate them, and a replaced result
stays in the source's history.
"""
from __future__ import annotations

import sqlite3
import uuid
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Set

from PySide6.QtCore import QObject

from core.evaluation import score_record
from core.evaluation.journal_data import JournalData
from core.evaluation.offline_source_evaluator import OfflineSourceEvaluator, SourceEvaluation
from core.evaluation.score_record import ScoreRecord
from core.events.domains.citation_events import CitationIntent
from core.events.domains.discovery_events import DiscoveryEvent
from core.events.domains.document_events import DocumentEvent
from core.events.domains.evaluation_events import (SourceEvalEvent, SourceEvalEventPayload, SourceEvalIntent,
                                                   SourceEvalPayload)
from core.events.domains.project_events import ProjectEvent
from core.events.event_bus import EventBus
from core.registries.source_scoring_registry import build_default_source_scoring_registry
from core.services._shared.qt_tasks import SerialTaskQueue
from core.services.document.source_evaluation_workers import EvaluationJob, MetadataWorker, ScoringWorker
from core.services.notifications import NotificationAction, current, notify

RECALCULATE_ACTION, OUTDATED_KEY = "evaluation.recalculate_outdated", "evaluation.outdated"


class SourceEvaluationService(QObject):
    """Headless; talks through the EventBus. ``register_metric`` lets plugins add checks."""

    def __init__(self, project_manager: Any, journal_data: JournalData, citation_manager: Any = None) -> None:
        super().__init__()
        self._pm, self._cm, self.data = project_manager, citation_manager, journal_data
        self._registry = build_default_source_scoring_registry()
        self._evaluator = OfflineSourceEvaluator(journal_data, self._registry)
        self._bus: EventBus = EventBus.get_instance()
        self._tasks = SerialTaskQueue(self)
        self._pending: Set[str] = set()
        self._workers: Dict[str, Any] = {}
        self._waiting_for_user: Dict[str, EvaluationJob] = {}
        self._to_recalculate: Deque[str] = deque()
        self._recalculating, self._recalculated = "", 0

        self._bus.document_added.connect(self._on_document_added)
        self._bus.discovery_state_changed.connect(self._on_discovery_state_changed)
        self._bus.source_eval_action_requested.connect(self._on_eval_action_requested)
        self._bus.source_eval_state_changed.connect(self._on_eval_state_changed)
        self._bus.citation_action_requested.connect(self._on_citation_action)
        self._bus.project_loaded.connect(self._on_project_loaded)
        if current() is not None:
            current().register_action(RECALCULATE_ACTION, lambda _payload: self.recalculate_outdated(), on_ui=True)

    # ------------------------------------------------------------ events

    def _on_document_added(self, event, payload) -> None:
        if event == DocumentEvent.DOCUMENT_ADDED and getattr(payload, "path", None):
            self._pending.add(payload.path)

    def _on_discovery_state_changed(self, event, payload) -> None:
        path = getattr(payload, "source_path", None)
        if event != DiscoveryEvent.EXTRACTION_COMPLETE or path not in self._pending:
            return
        self._pending.discard(path)
        if not self.outdated_reason(path):
            self._find_metadata(EvaluationJob(path))

    def _on_eval_action_requested(self, intent, payload) -> None:
        path = getattr(payload, "pdf_path", None)
        if intent != SourceEvalIntent.RUN_EVALUATION or not path:
            return
        self._pending.discard(path)
        given = {name: value for name in ("doi", "journal", "issn") if (value := getattr(payload, name, None))}
        self._find_metadata(EvaluationJob(path, user_requested=True, given=given))

    def _on_eval_state_changed(self, event, payload) -> None:
        if event != SourceEvalEvent.METADATA_PROVIDED:
            return
        job = self._waiting_for_user.pop(getattr(payload, "correlation_id", None), None)
        if job is None:
            return
        entered = {name: value for name in ("doi", "journal", "issn") if (value := getattr(payload, name, None))}
        job.given.update(entered)
        job.fill(entered)
        self._score(job)

    def _on_citation_action(self, intent, payload) -> None:
        """The citation dock has already saved the edit. An outdated result is left for the user to recalculate."""
        data = getattr(payload, "data", None)
        if intent != CitationIntent.UPDATE_ENTRY or not isinstance(data, dict):
            return
        path = data.get("doc_id") or data.get("path")
        if path and self.get_record(path) is not None and not self.outdated_reason(path):
            self._find_metadata(EvaluationJob(path))

    # ------------------------------------------------------------ evaluating

    def _find_metadata(self, job: EvaluationJob) -> None:
        self._bus.source_eval_state_changed.emit(SourceEvalEvent.EVALUATION_STARTED,
                                                 SourceEvalEventPayload(pdf_path=job.path))
        record = self.get_record(job.path)
        if record:
            job.earlier = record.inputs.get("entered", record.inputs)
        worker = MetadataWorker(job, self._evaluator, self._cm, self._pm)
        worker.ready.connect(self._on_metadata_ready)
        self._start(job.path, worker)

    def _start(self, path: str, worker: Any) -> None:
        worker.failed.connect(self._on_failed)
        self._workers[uuid.uuid4().hex] = worker
        worker.finished.connect(self._forget_finished)
        worker.start()

    def _forget_finished(self) -> None:
        self._workers = {key: worker for key, worker in self._workers.items() if not worker.isFinished()}

    def _on_metadata_ready(self, job: EvaluationJob) -> None:
        missing = [name for name, known in (("doi", job.doi), ("journal", job.journal or job.issns)) if not known]
        if not (missing and job.user_requested):
            self._score(job)
            return
        correlation_id = uuid.uuid4().hex
        self._waiting_for_user[correlation_id] = job
        self._bus.source_eval_state_changed.emit(SourceEvalEvent.METADATA_REQUESTED, SourceEvalEventPayload(
            pdf_path=job.path, correlation_id=correlation_id, missing_fields=missing, doi=job.doi, journal=job.journal))

    def _score(self, job: EvaluationJob) -> None:
        job.citations = self._load_citations_for_path(job.path)
        worker = ScoringWorker(job, self._evaluator)
        worker.ready.connect(self._on_scored)
        self._start(job.path, worker)

    def _on_scored(self, job: EvaluationJob, result: SourceEvaluation) -> None:
        self._persist(job, result)
        self._bus.source_eval_state_changed.emit(SourceEvalEvent.EVALUATION_COMPLETE, SourceEvalEventPayload(
            pdf_path=job.path, score=result.score, ledger=result.ledger_dicts, is_retracted=result.is_retracted,
            needs_manual_review=result.needs_manual_review, status=result.status, doi=result.doi, journal=result.journal))
        self._continue_recalculating(job.path)

    def _on_failed(self, path: str, error: str) -> None:
        self._bus.source_eval_state_changed.emit(SourceEvalEvent.EVALUATION_COMPLETE,
                                                 SourceEvalEventPayload(pdf_path=path, error=error))
        self._continue_recalculating(path)

    # ------------------------------------------------------------ outdated results

    def _on_project_loaded(self, event: Any = None, *_args) -> None:
        if event in (None, ProjectEvent.LOADED):
            self._to_recalculate.clear()
            self._recalculating, self._recalculated = "", 0
            self._tasks.submit(self._offer_recalculation)

    def outdated_paths(self) -> List[str]:
        with self._pm.db_lock:
            conn = getattr(self._pm, "_conn", None)
            if conn is None:
                return []
            try:
                rows = conn.execute("SELECT DISTINCT coalesce(json_extract(properties, '$.path'), origin_id) FROM entities WHERE "
                                    "entity_type = 'entity.source' AND json_extract(properties, '$.source_score') IS NOT NULL"
                                    ).fetchall()
            except sqlite3.Error:
                return []
        return [path for path, in rows if path and self.outdated_reason(path)]

    def _offer_recalculation(self) -> None:
        count = len(self.outdated_paths())
        if count:
            what = "evaluation in this project is" if count == 1 else "evaluations in this project are"
            notify(f"{count} source {what} outdated: they were made with an earlier method or older data. They stay as they "
                   "are until you recalculate them, and earlier results are kept.", "info", title="Outdated evaluations",
                   key=OUTDATED_KEY, action=NotificationAction("Recalculate", RECALCULATE_ACTION), can_silence=True)

    def recalculate_outdated(self) -> int:
        """Queue every outdated result, one document at a time. Only called on the user's request."""
        if self._recalculating:
            return 0
        self._to_recalculate = deque(self.outdated_paths())
        self._recalculated = 0
        count = len(self._to_recalculate)
        self._next_recalculation()
        return count

    def _next_recalculation(self) -> None:
        self._recalculating = self._to_recalculate.popleft() if self._to_recalculate else ""
        if self._recalculating:
            self._find_metadata(EvaluationJob(self._recalculating))
        elif self._recalculated:
            notify(f"Recalculated: {self._recalculated}. The earlier results are kept with each source.", "success",
                   key="evaluation.recalculated")

    def _continue_recalculating(self, path: str) -> None:
        if path and path == self._recalculating:
            self._recalculated += 1
            self._next_recalculation()

    # ------------------------------------------------------------ stored results

    def _load_citations_for_path(self, path: str) -> List[Dict]:
        """The papers this source cites, once each."""
        source = self._entity(path)
        found: Dict[str, Dict] = {}
        if source is None:
            return []
        db = self._pm.db_graph
        for relation in db.get_relations_for_entity(source.id, as_source=True, as_target=False):
            if getattr(relation, "relation_type", "") == "relation.references" and (cited := db.get_entity(relation.target_id)):
                if key := cited.properties.get("citation_key"):
                    found.setdefault(key, dict(cited.properties))
        return list(found.values())

    def _persist(self, job: EvaluationJob, result: SourceEvaluation) -> None:
        entity = self._entity(job.path)
        if entity is None:
            return
        inputs = {**result.inputs, "entered": {**job.earlier, **job.given}}
        score_record.store(entity.properties, score=result.score, ledger=result.ledger_dicts, status=result.status,
                           data=result.data, inputs=inputs)
        self._pm.db_graph.upsert_entity(entity)

    def _entity(self, path: str) -> Any:
        db = getattr(self._pm, "db_graph", None)
        try:
            return db.get_source_entity_by_path(path) if db else None
        except sqlite3.Error as exc:
            print(f"[SourceEvaluation] The source could not be read: {exc}")
            return None

    def get_record(self, path: str) -> Optional[ScoreRecord]:
        entity = self._entity(path)
        return score_record.read(entity.properties) if entity else None

    def outdated_reason(self, path: str) -> str:
        record = self.get_record(path)
        return record.outdated_reason(self.data.versions()) if record else ""

    def get_score_for_path(self, path: str) -> Optional[int]:
        record = self.get_record(path)
        return record.score if record else None

    def get_ledger_for_path(self, path: str) -> Optional[List[Dict]]:
        record = self.get_record(path)
        return record.ledger if record else None

    # ------------------------------------------------------------ plugins and exit

    def register_metric(self, defn) -> None:
        self._registry.register(defn)

    def remove_plugin_metrics(self, plugin_id: str) -> None:
        self._registry.remove_by_plugin(plugin_id)

    def shutdown(self) -> None:
        self._to_recalculate.clear()
        self._tasks.finish()
        for worker in list(self._workers.values()):
            worker.wait(3000)
