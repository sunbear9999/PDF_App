"""Background steps of a source evaluation: find the DOI, journal and ISSN, then run the checks."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

from PySide6.QtCore import QThread, Signal

from core.evaluation.identifiers import name_key, normalize_doi, split_issns
from core.evaluation.offline_source_evaluator import OfflineSourceEvaluator
from core.services.document.evaluation_bibliography import extract_bibliography_from_pdf

_JOURNAL_FIELDS = ("journal", "container-title", "publicationTitle")


@dataclass
class EvaluationJob:
    """One document on its way through both steps."""

    path: str
    user_requested: bool = False
    given: Dict[str, Any] = field(default_factory=dict)         # entered by the user; wins over everything
    earlier: Dict[str, Any] = field(default_factory=dict)       # entered for an earlier evaluation; last resort
    doi: str = ""
    journal: str = ""
    issns: List[str] = field(default_factory=list)
    has_meta: bool = False
    has_refs: bool = False
    citations: List[Dict] = field(default_factory=list)

    def fill(self, facts: Dict[str, Any]) -> None:
        """Take what is still unknown from a citation record or an earlier result."""
        extra = facts.get("fields") if isinstance(facts.get("fields"), dict) else {}
        first = lambda names: next((v for n in names for v in (facts.get(n), extra.get(n)) if v), "")  # noqa: E731
        self.doi = self.doi or normalize_doi(first(("doi", "DOI")))
        journal = str(first(_JOURNAL_FIELDS)).strip()
        # An ISSN belongs to the journal it was recorded with, not to another name.
        if not self.journal or not journal or name_key(self.journal) == name_key(journal):
            self.issns = self.issns or split_issns(first(("issn", "ISSN", "issns")))
        self.journal = self.journal or journal


class MetadataWorker(QThread):
    """Order: what the user entered, the stored citation, the file itself (with Crossref when online),
    the values of the previous evaluation, and last an ISSN printed on the first pages."""

    ready = Signal(object)
    failed = Signal(str, str)

    def __init__(self, job: EvaluationJob, evaluator: OfflineSourceEvaluator, citation_manager: Any,
                 project_manager: Any) -> None:
        super().__init__()
        self._job, self._evaluator, self._cm, self._pm = job, evaluator, citation_manager, project_manager

    def run(self) -> None:
        job = self._job
        try:
            job.fill(job.given)
            stored = self._stored()
            job.fill(stored)
            if not (job.doi and job.journal):
                job.fill(self._extracted(stored))
            job.fill(job.earlier)
            if not job.issns and not job.given.get("journal"):
                job.issns = self._evaluator.printed_issns(Path(job.path))
            job.has_meta, job.has_refs = self._evaluator.extract_structural_flags(Path(job.path))
            self.ready.emit(job)
        except Exception as exc:
            self.failed.emit(job.path, str(exc))

    def _stored(self) -> Dict[str, Any]:
        try:
            return self._pm.get_citation(self._job.path) or {}
        except Exception as exc:
            print(f"[SourceEvaluation] The citation record could not be read: {exc}")
            return {}

    def _extracted(self, stored: Dict[str, Any]) -> Dict[str, Any]:
        """Details read from the file. They complete the citation record and never replace what is in it."""
        if self._cm is None:
            return {}
        try:
            found = self._cm.extract_metadata(self._job.path) or {}
            if self._job.doi and normalize_doi(found.get("doi")) != self._job.doi:
                return {}               # the first DOI in the file belongs to another paper
            new = {name: value for name, value in found.items() if value and not stored.get(name)}
            if new.keys() - {"doc_id"}:
                self._pm.upsert_citation({**stored, **new, "doc_id": self._job.path})
            return found
        except Exception as exc:
            print(f"[SourceEvaluation] The document's details could not be read: {exc}")
            return {}


class ScoringWorker(QThread):
    ready = Signal(object, object)          # EvaluationJob, SourceEvaluation
    failed = Signal(str, str)

    def __init__(self, job: EvaluationJob, evaluator: OfflineSourceEvaluator) -> None:
        super().__init__()
        self._job, self._evaluator = job, evaluator

    def run(self) -> None:
        job = self._job
        try:
            citations = job.citations or extract_bibliography_from_pdf(job.path)
            result = self._evaluator.run_scoring(Path(job.path), job.doi, job.journal, job.has_meta,
                                                 job.has_refs or bool(citations), citations, job.issns)
            self.ready.emit(job, result)
        except Exception as exc:
            self.failed.emit(job.path, str(exc))
