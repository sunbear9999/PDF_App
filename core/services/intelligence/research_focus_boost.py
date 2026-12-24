"""Opt-in: rank passages about research focuses (★) higher in chat and search.

When the project setting ``boost_research_focus`` is on, this retrieval provider
adds one more signal list to ``HybridRetrievalService``'s rank fusion: sentences
that mention a focused entity *and* share words with the question, most shared
words first. Fusion then lifts those passages; nothing is removed and no score
from other signals changes. The provider re-registers when focuses change, which
changes the retrieval cache key, so cached answers do not hide the change.

Off by default: it changes what chat sees, so the user turns it on in AI Setup.
"""
from __future__ import annotations

import json
import re
from typing import Any, List

from core.db.research_focus_queries import FOCUS_IDS_SQL
from core.events.domains.intelligence_events import IntelligenceEvent
from core.models.intelligence_models import RetrievalPlan, RetrievalResult

SETTING = "boost_research_focus"
PROVIDER_ID = "research_focus"
MAX_CANDIDATES = 2000
MAX_RESULTS = 30
MIN_WORD = 4
_STOP = {"what", "which", "where", "when", "does", "about", "with", "from", "that", "this", "have", "were", "they",
         "their", "there", "into", "than", "then", "them", "your", "some", "more", "most", "much", "many"}


def query_words(text: str) -> List[str]:
    words = [w for w in re.findall(r"\w+", str(text or "").casefold()) if len(w) >= MIN_WORD and w not in _STOP]
    return list(dict.fromkeys(words))[:12]


class ResearchFocusBoost:
    def __init__(self, project_manager: Any, policy_service: Any, retrieval: Any) -> None:
        self.project_manager, self.policy_service, self.retrieval = project_manager, policy_service, retrieval

    def install(self, bus: Any = None) -> None:
        self.retrieval.register_provider(PROVIDER_ID, self)
        signal = getattr(bus, "intelligence_state_changed", None)
        if signal is not None:
            signal.connect(self._changed)

    def _changed(self, event, _payload=None) -> None:
        if event == IntelligenceEvent.RESEARCH_FOCUS_CHANGED:
            self.retrieval.register_provider(PROVIDER_ID, self)       # new cache key

    def __call__(self, plan: RetrievalPlan) -> List[RetrievalResult]:
        return self.provide(plan)

    def cache_token(self) -> str:
        """Switching the setting changes the retrieval cache key."""
        return "on" if self.enabled() else "off"

    def enabled(self) -> bool:
        try:
            return bool(self.policy_service.get_project_settings().get(SETTING, False))
        except Exception:
            return False

    def provide(self, plan: RetrievalPlan) -> List[RetrievalResult]:
        db = getattr(self.project_manager, "db_intelligence", None)
        words = query_words(plan.query)
        if db is None or not db._conn or not words or not self.enabled():
            return []
        focused = {db.resolve_current_artifact_id(t) or t for (t,) in db._conn.execute(FOCUS_IDS_SQL).fetchall()}
        if not focused:
            return []
        marks = ",".join("?" for _ in focused)
        params: list = sorted(focused)
        scope = ""
        allowed = list(plan.allowed_source_ids or plan.source_scope.source_ids or [])
        if allowed:
            scope = f" AND s.source_id IN ({','.join('?' for _ in allowed)})"
            params += allowed
        rows = db._conn.execute(
            "SELECT DISTINCT s.artifact_id, s.artifact_type, s.source_id, s.exact_text, s.locator_json, s.section_path_json "
            "FROM intelligence_artifacts m JOIN intelligence_artifacts s "
            "ON s.artifact_id = json_extract(m.metadata_json, '$.evidence_artifact_id') "
            f"WHERE m.artifact_type='entity_mention' AND m.parent_artifact_id IN ({marks}) AND m.status='complete' "
            "AND s.status='complete' AND s.review_state NOT IN ('rejected','superseded')" + scope + " LIMIT ?",
            (*params, MAX_CANDIDATES)).fetchall()
        scored = []
        for identity, kind, source_id, text, locator, section in rows:
            folded = str(text or "").casefold()
            shared = sum(1 for w in words if w in folded)
            if shared:
                scored.append((shared, identity, kind, source_id, text, locator, section))
        scored.sort(key=lambda r: (-r[0], r[1]))
        return [self._result(row, len(words)) for row in scored[:MAX_RESULTS]]

    @staticmethod
    def _result(row, total: int) -> RetrievalResult:
        shared, identity, kind, source_id, text, locator, section = row
        score = round(shared / total, 4)
        return RetrievalResult(
            artifact_id=identity, artifact_type=kind or "sentence", source_id=source_id,
            locator=json.loads(locator or "{}"), section_path=json.loads(section or "[]"), exact_text=text or "",
            score=score, score_breakdown={"research_focus": score},
            retrieval_reason="Mentions a research focus (★) and words from the question")
