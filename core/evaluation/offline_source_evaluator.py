"""Evaluate a document offline. DOI, journal and ISSN are resolved by the caller."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import fitz

from core.evaluation import journal_data as J
from core.evaluation.identifiers import find_issns, normalize_doi, split_issns
from core.evaluation.source_checks import NOTICES_ID
from core.registries.source_scoring_registry import (MetricResult, SourceFacts, SourceScoringRegistry,
                                                     build_default_source_scoring_registry)

ISSN_PAGES = 2
_REFERENCES = re.compile(r"\b(references|bibliography|works\s+cited)\b", re.I)
_OLD_FATAL_POINTS = -999        # how plugin metrics written earlier say "this voids the result"


@dataclass
class SourceEvaluation:
    filepath: Path
    doi: str = ""
    journal: str = ""
    issns: Tuple[str, ...] = ()
    score: int = 0                  # share of the document checks that are met, 0-100
    status: str = ""                # what the notices say about the paper itself
    needs_manual_review: bool = False
    data: Dict[str, str] = field(default_factory=dict)
    ledger: List[MetricResult] = field(default_factory=list)

    @property
    def is_retracted(self) -> bool:
        return self.status == J.RETRACTED

    @property
    def ledger_dicts(self) -> List[Dict]:
        return [asdict(row) for row in self.ledger]

    @property
    def inputs(self) -> Dict:
        return {"doi": self.doi, "journal": self.journal, "issns": list(self.issns)}


class OfflineSourceEvaluator:
    def __init__(self, data: J.JournalData, registry: Optional[SourceScoringRegistry] = None) -> None:
        self.data = data
        self._registry = registry or build_default_source_scoring_registry()

    def extract_structural_flags(self, pdf_path: Path) -> Tuple[bool, bool]:
        """(has details about itself, has a list of references in its second half)."""
        try:
            with fitz.open(str(pdf_path)) as doc:
                meta = doc.metadata or {}
                has_meta = any(meta.get(name) for name in ("title", "author", "creator", "producer"))
                has_refs = any(_REFERENCES.search(doc.load_page(number).get_text())
                               for number in range(len(doc) // 2, len(doc)))
                return bool(has_meta), has_refs
        except Exception:
            return False, False

    def printed_issns(self, pdf_path: Path) -> List[str]:
        """ISSNs the first pages name as such."""
        try:
            with fitz.open(str(pdf_path)) as doc:
                return find_issns("\n".join(doc.load_page(number).get_text() for number in range(min(ISSN_PAGES, len(doc)))))
        except Exception:
            return []

    def run_scoring(self, pdf_path: Path, doi: Optional[str], journal: Optional[str], has_meta: bool,
                    has_references: bool, extracted_citations: Optional[List[Dict]] = None,
                    issns: Iterable[str] = ()) -> SourceEvaluation:
        """Run every registered metric. One that fails is reported and leaves the others alone."""
        result = SourceEvaluation(Path(pdf_path), normalize_doi(doi), str(journal or "").strip(), tuple(split_issns(issns)))
        facts = SourceFacts(str(pdf_path), self.data, result.doi, result.journal, result.issns, has_meta, has_references,
                            list(extracted_citations or []))
        for defn in list(self._registry.all()):
            try:
                result.ledger.append(defn.metric_cls().assess(facts))
            except Exception as exc:
                result.ledger.append(MetricResult(defn.id, defn.label, 0, 0, f"This check failed: {exc}", status=J.UNAVAILABLE))
        self._sum_up(result)
        return result

    def _sum_up(self, result: SourceEvaluation) -> None:
        voided = [row for row in result.ledger if row.points <= _OLD_FATAL_POINTS]
        for row in voided:
            row.points, row.status = 0, J.RETRACTED
        result.status = J.RETRACTED if voided else next((r.status for r in result.ledger if r.metric_id == NOTICES_ID), "")
        result.needs_manual_review = result.status == J.UNCLEAR
        result.data = self.data.versions()
        possible = sum(row.max_points for row in result.ledger)
        if possible and not result.is_retracted:
            result.score = max(0, min(100, round(100 * sum(row.points for row in result.ledger) / possible)))
