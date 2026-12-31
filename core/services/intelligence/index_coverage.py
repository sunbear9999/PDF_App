"""Tell the user when meaning search runs over sources it cannot fully search.

Every vector search (chat RAG through ``retrieval_vectors._vector_search``, the
Reading list's General terms, blueprint and plugin retrieval built on them) calls
:func:`note_search`. A background check then compares, per source, eligible
passages with complete vectors and the producer version of its last Embeddings
run, and raises one toast per source and session through the notification
service, with an "Index now" button that queues the Embeddings stage.
Callers need no code of their own to warn about missing embeddings.

States: ``unindexed`` (no vectors), ``partial`` (a run stopped part way, or new
passages arrived) and ``outdated`` (indexed by an Embeddings version before the
current one, e.g. without task prefixes). The check never blocks the search.
"""
from __future__ import annotations

import threading
import time
from typing import Dict, Iterable, List, Optional, Set, Tuple

from core.backends.embedding_errors import EmbeddingServerUnavailable
from core.services.intelligence.embedding_identity import model_spellings
from core.services.intelligence.reading_list.vector_coverage import missing_vectors
from core.services.intelligence.vector_fit import IndexDoesNotFit
from core.services.notifications import OPEN_AI_SETUP, NotificationAction

EMBEDDINGS_STAGE = "embeddings"
REINDEX_ACTION = "intelligence.reindex_sources"
NOTICE_KEY = "intelligence.index_coverage"
AI_OFF_KEY = "intelligence.meaning_search_needs_ai"
SEARCH_FAILED_KEY = "intelligence.meaning_search_failed"
MISFIT_KEY = "intelligence.index_does_not_fit"
OK_TTL_S = 120.0                    # a source found complete is not re-checked for this long
MAX_NAMED = 3
STATE_TEXT = {"unindexed": "not indexed", "partial": "only partly indexed",
              "outdated": "indexed by an older Papyrus"}


class IndexCoverageMonitor:
    def __init__(self, project_manager, llm_manager, scheduler=None, stage_registry=None, notifications=None):
        self.project_manager = project_manager
        self.llm_manager = llm_manager
        self.scheduler = scheduler
        self.stage_registry = stage_registry
        self.notifications = notifications
        self._lock = threading.Lock()
        self._db_identity = None
        self._ok_until: Dict[str, float] = {}
        self._warned: Set[Tuple[str, str]] = set()
        self._running = False
        if notifications is not None:
            notifications.register_action(REINDEX_ACTION, self._reindex_action)
        if scheduler is not None and hasattr(scheduler, "add_stage_listener"):
            scheduler.add_stage_listener(self._on_stage)

    # ------------------------------------------------------------- entry

    def note_search(self, source_ids: Optional[Iterable[str]] = None, *, wait: bool = False) -> None:
        """A meaning search is about to run over ``source_ids`` (None = whole project)."""
        if self.notifications is None:
            return
        if not getattr(self.llm_manager, "ai_enabled", False):
            self.notifications.notify(
                "Meaning search needs an embedding model, so only exact words were matched.",
                "info", key=AI_OFF_KEY, once=True, can_silence=True,
                action=NotificationAction("Open AI Setup", OPEN_AI_SETUP))
            return
        wanted = [str(s) for s in source_ids] if source_ids else None
        if wait:
            self.check(wanted)
            return
        with self._lock:
            if self._running:
                return
            self._running = True
        threading.Thread(target=self._check_in_background, args=(wanted,),
                         name="index-coverage-check", daemon=True).start()

    def search_failed(self, error: Exception) -> None:
        """The embedding call itself failed (model server down), or the index belongs to another model."""
        if self.notifications is not None and isinstance(error, IndexDoesNotFit):
            self.notifications.notify(
                f"{error} Results use exact words only. Index again to use meaning search here.",
                "warning", title="Meaning search is off for this project", key=MISFIT_KEY, cooldown=300, can_silence=True,
                action=NotificationAction("Index again", REINDEX_ACTION, {"remake": True}))
        elif self.notifications is not None:
            reason = ("the embedding model did not answer. Is it installed and running?"
                      if isinstance(error, EmbeddingServerUnavailable) else error)     # not the text of a network error
            self.notifications.notify(
                f"Meaning search failed, so results use exact words only: {reason}",
                "warning", key=SEARCH_FAILED_KEY, cooldown=300, can_silence=True,
                action=NotificationAction("Open AI Setup", OPEN_AI_SETUP))

    def _check_in_background(self, wanted) -> None:
        try:
            self.check(wanted)
        except Exception as exc:            # a notice must never break a search
            print(f"[IndexCoverage] check failed: {exc}")
        finally:
            with self._lock:
                self._running = False

    # ------------------------------------------------------------- check

    def check(self, source_ids: Optional[List[str]] = None) -> Dict[str, str]:
        """``{source_id: state}`` for sources newly found incomplete (and notify about them)."""
        pm = self.project_manager
        db = getattr(pm, "db_intelligence", None)
        model = self._model_name()
        if db is None or not model:
            return {}
        self._reset_if_project_changed(db)
        now = time.monotonic()
        with self._lock:
            skip = {sid for sid, until in self._ok_until.items() if until > now}
        if source_ids is not None:
            source_ids = [sid for sid in source_ids if sid not in skip]
            if not source_ids:
                return {}
        states = self._states(pm, db, source_ids, model)
        fresh = self._fresh(states, source_ids, skip, now)
        if fresh:
            self._notify(fresh)
        return fresh

    def _states(self, pm, db, source_ids, model) -> Dict[str, str]:
        lock = getattr(pm, "db_lock", None) or threading.Lock()
        with lock:
            missing = missing_vectors(db, source_ids, model)
            totals = _embedded_counts(db, model)
            outdated = self._outdated(db, source_ids)
        states = {sid: ("unindexed" if not totals.get(sid) else "partial") for sid in missing}
        for sid in outdated:
            states.setdefault(sid, "outdated")
        return states

    def _fresh(self, states, source_ids, skip, now) -> Dict[str, str]:
        with self._lock:
            checked = source_ids if source_ids is not None else None
            for sid in (checked or []):
                if sid not in states:
                    self._ok_until[sid] = now + OK_TTL_S
            fresh = {sid: state for sid, state in states.items()
                     if sid not in skip and (sid, state) not in self._warned}
            self._warned.update(fresh.items())
        return fresh

    def _outdated(self, db, source_ids) -> Set[str]:
        current = self._current_version()
        conn = getattr(db, "_conn", None)
        if not current or conn is None:
            return set()
        try:
            # SQLite returns the bare columns of the MAX row: the latest complete run per source.
            rows = [(sid, version) for sid, version, _ in conn.execute(
                "SELECT source_id, producer_version, MAX(COALESCE(finished_at, created_at, '')) "
                "FROM intelligence_stage_runs WHERE stage=? AND status='complete' GROUP BY source_id",
                (EMBEDDINGS_STAGE,)).fetchall()]
        except Exception:
            return set()
        wanted = set(source_ids) if source_ids is not None else None
        return {sid for sid, version in rows
                if (wanted is None or sid in wanted) and version and str(version) != current}

    def _current_version(self) -> str:
        spec = self.stage_registry.get(EMBEDDINGS_STAGE) if self.stage_registry is not None else None
        return str(getattr(spec, "producer_version", "") or "")

    def _model_name(self) -> str:
        getter = getattr(self.llm_manager, "_embedding_model_name", None)
        value = getter() if callable(getter) else getter
        return str(value or getattr(self.llm_manager, "embedding_model", "") or "")

    def _reset_if_project_changed(self, db) -> None:
        with self._lock:
            if self._db_identity != id(db):
                self._db_identity = id(db)
                self._ok_until.clear()
                self._warned.clear()

    # ------------------------------------------------------------- notice

    def _notify(self, fresh: Dict[str, str]) -> None:
        titles = self._titles(fresh)
        ids = sorted(fresh)
        kinds = sorted({STATE_TEXT[state] for state in fresh.values()})
        named = ", ".join(titles[sid] for sid in ids[:MAX_NAMED]) + ("…" if len(ids) > MAX_NAMED else "")
        subject = f"“{named}” is" if len(ids) == 1 else f"{len(ids)} sources ({named}) are"
        missing = any(state != "outdated" for state in fresh.values())
        effect = ("so some passages can only be found by their exact words" if missing
                  else "so its similarity scores are less reliable" if len(ids) == 1
                  else "so their similarity scores are less reliable")
        from core.services.todo.housekeeping import later_action
        self.notifications.notify(
            f"{subject} {' or '.join(kinds)} for meaning search, {effect}. Index to fix this.",
            "warning", title="Meaning search is incomplete" if missing else "Meaning search index is out of date",
            key=NOTICE_KEY, cooldown=0, can_silence=True,
            action=NotificationAction("Index now", REINDEX_ACTION, {"source_ids": ids}),
            extra_actions=(later_action(ids, {sid: titles[sid] for sid in ids}),))

    def _titles(self, fresh) -> Dict[str, str]:
        try:
            sources = {s.get("id"): s for s in self.project_manager.list_sources() or []}
        except Exception:
            sources = {}
        result = {}
        for sid in fresh:
            source = sources.get(sid) or {}
            path = str(source.get("path") or "").replace("\\", "/")
            result[sid] = source.get("title") or path.rsplit("/", 1)[-1] or sid
        return result

    def _reindex_action(self, payload) -> None:
        source_ids = payload.get("source_ids") or []
        if payload.get("remake"):           # every stored vector is foreign: none may be reused
            source_ids = [source["id"] for source in self.project_manager.list_sources() or []]
            self._set_aside_vectors(source_ids)
        queued = self.reindex(source_ids)
        self.notifications.notify(
            f"Indexing queued for {queued} source(s). Meaning search covers them once Embeddings finishes."
            if queued else "Nothing was queued: the sources are no longer in this project.",
            "success" if queued else "info")

    def reindex(self, source_ids: Iterable[str]) -> int:
        """Queue Embeddings for these sources; current vectors are reused, missing or old ones remade."""
        if self.scheduler is None:
            raise ValueError("Processing is unavailable; use Processing → Run missing on each source.")
        known = {s.get("id") for s in self.project_manager.list_sources() or []}
        queued = 0
        for source_id in [s for s in source_ids if s in known]:
            jobs = self.scheduler.enqueue_source(source_id, stages=[EMBEDDINGS_STAGE], force_stages=[EMBEDDINGS_STAGE])
            if was_queued(self.scheduler, jobs, source_id, EMBEDDINGS_STAGE):
                queued += 1
        return queued

    def _set_aside_vectors(self, source_ids: List[str]) -> None:
        pm = self.project_manager
        with getattr(pm, "db_lock", None) or threading.Lock():
            from core.services.intelligence.entity_index_service import PROJECT_SCOPE
            for source_id in [*source_ids, PROJECT_SCOPE]:
                pm.db_intelligence.mark_artifact_embeddings_status(source_id, "stale")

    def _on_stage(self, source_id, stage, status) -> None:
        """A finished Embeddings run makes the source worth checking (and warning about) again."""
        if stage != EMBEDDINGS_STAGE:
            return
        with self._lock:
            self._ok_until.pop(source_id, None)
            self._warned = {item for item in self._warned if item[0] != source_id}


def was_queued(scheduler, jobs, source_id: str, stage: str) -> bool:
    """Did ``enqueue_source`` queue the stage? Called off the Qt thread (toast actions run on a
    worker), the scheduler hands job creation to the Qt thread and returns no jobs yet; the
    stage is then marked in its job table, which is what counts."""
    if jobs:
        return True
    return (source_id, stage) in (getattr(scheduler, "_jobs_by_key", None) or {})


def _embedded_counts(db, model: str) -> Dict[str, int]:
    conn = getattr(db, "_conn", None)
    if conn is None:
        return {}
    try:
        return dict(conn.execute(
            "SELECT source_id, COUNT(*) FROM intelligence_artifact_embeddings WHERE embedding_ref_type='chroma' "
            "AND status='complete' AND model_name IN (?,?) GROUP BY source_id", model_spellings(model)).fetchall())
    except Exception:
        return {}


# --------------------------------------------------------------- module access

_monitor: Optional[IndexCoverageMonitor] = None


def install(monitor: Optional[IndexCoverageMonitor]) -> None:
    global _monitor
    _monitor = monitor


def note_search(source_ids: Optional[Iterable[str]] = None) -> None:
    monitor = _monitor
    if monitor is not None:
        try:
            monitor.note_search(source_ids)
        except Exception as exc:
            print(f"[IndexCoverage] {exc}")


def search_failed(error: Exception) -> None:
    monitor = _monitor
    if monitor is not None:
        monitor.search_failed(error)
