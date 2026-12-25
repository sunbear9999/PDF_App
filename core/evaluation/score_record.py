"""How an evaluation is kept on its source, and when a kept one is out of date.

Results are never replaced without a trace: ``store`` moves the earlier one to ``score_history``.
Results without ``score_method`` come from Papyrus versions that used SCImago ranks and a list of
"predatory" journals; they stay readable and are marked as outdated.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List

METHOD = 2          # raise when the same facts would give another result
RETRACTED = "retracted"
KINDS = ("openalex", "doaj", "retractions")
_FIELDS = ("source_score", "score_ledger", "score_computed_at", "score_method", "score_status", "score_data", "score_inputs")


@dataclass
class ScoreRecord:
    score: int
    ledger: List[Dict[str, Any]] = field(default_factory=list)
    computed_at: str = ""
    method: int = 1
    status: str = ""
    data: Dict[str, str] = field(default_factory=dict)          # dataset -> date of its data
    inputs: Dict[str, Any] = field(default_factory=dict)        # doi, journal, issns
    history: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def is_retracted(self) -> bool:
        return self.status == RETRACTED

    def outdated_reason(self, data_now: Dict[str, str]) -> str:
        """Empty when the record is current. ``data_now`` is ``JournalData.versions()``."""
        if self.method != METHOD:
            return "It was made with an earlier method that Papyrus no longer uses."
        newer = [kind for kind in KINDS if data_now.get(kind, "") > self.data.get(kind, "")]
        return "Newer journal or retraction data is available." if newer else ""


def read(properties: Dict[str, Any]) -> ScoreRecord | None:
    try:
        score = int(properties["source_score"])
    except (KeyError, TypeError, ValueError):
        return None
    ledger = [row for row in properties.get("score_ledger") or [] if isinstance(row, dict)]
    return ScoreRecord(score, ledger, str(properties.get("score_computed_at") or ""),
                       int(properties.get("score_method") or 1), str(properties.get("score_status") or ""),
                       dict(properties.get("score_data") or {}),
                       dict(properties.get("score_inputs") or _inputs_from_old_ledger(ledger)),
                       list(properties.get("score_history") or []))


def _inputs_from_old_ledger(ledger: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Earlier versions kept the DOI and journal only inside their explanations."""
    found: Dict[str, Any] = {}
    for row in ledger:
        text = str(row.get("reasoning") or "")
        if row.get("metric_id") == "doi" and (match := re.search(r"DOI found: (\S+)", text)):
            found["doi"] = match[1].rstrip(".,;")
        if row.get("metric_id") == "venue" and (match := re.search(r"(?:journal|access\)|DOAJ): (.+)$", text)):
            found["journal"] = match[1].strip()
    return found


def store(properties: Dict[str, Any], *, score: int, ledger: list, status: str, data: Dict[str, str],
          inputs: Dict[str, Any]) -> None:
    """Write a new result into a source's properties and keep the one it replaces."""
    earlier = {name: properties[name] for name in _FIELDS if name in properties}
    new = {"source_score": score, "score_ledger": ledger, "score_method": METHOD, "score_status": status,
           "score_data": data, "score_inputs": inputs}
    if "source_score" in earlier and any(earlier.get(name) != value for name, value in new.items()):
        properties["score_history"] = [*(properties.get("score_history") or []), earlier]
    properties.update(new, score_computed_at=datetime.now(timezone.utc).isoformat())


def short_text(properties: Dict[str, Any]) -> str:
    """For a badge: the result, or why it should not be read as one."""
    record = read(properties)
    if record is None:
        return ""
    if record.method != METHOD:
        return "outdated"
    return "retracted" if record.is_retracted else f"{record.score}%"
