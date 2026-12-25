"""Opt-in focus boost for chat retrieval, and the Reading List blueprint step."""
import json
from types import SimpleNamespace

from core.engine.steps.reading_list_step import ReadingListStep, _terms
from core.events.domains.intelligence_events import IntelligenceEvent
from core.models.intelligence_models import ArtifactRecord, RetrievalPlan
from core.services.intelligence.hybrid_retrieval_service import HybridRetrievalService
from core.services.intelligence.research_focus_boost import ResearchFocusBoost
from core.services.intelligence.research_focus_service import ResearchFocusService
from tests.services.intelligence.test_reading_list_service import _project
from tests.services.intelligence.vector_fakes import Project, add_entity


class Policy:
    def __init__(self, on):
        self.on = on

    def get_project_settings(self):
        return {"boost_research_focus": self.on}


def _setup(on=True):
    pm = Project()
    add_entity(pm, "rcv", "Ranked Choice Voting", "LAW")
    db = pm.db_intelligence
    for identity, text in (("s1", "Ranked choice voting raised turnout in Maine."), ("s2", "Ranked choice voting is old.")):
        db.upsert_artifact(ArtifactRecord(artifact_id=identity, source_id="src", artifact_type="sentence",
                                          storage_ref_type="t", storage_ref_id=identity, exact_text=text,
                                          locator={"page": 3}))
        db.upsert_artifact(ArtifactRecord(artifact_id="m" + identity, source_id="src", artifact_type="entity_mention",
                                          storage_ref_type="t", storage_ref_id="m" + identity, exact_text="RCV",
                                          parent_artifact_id="rcv", metadata={"evidence_artifact_id": identity}))
    retrieval = HybridRetrievalService(project_manager=pm)
    return pm, ResearchFocusBoost(pm, Policy(on), retrieval), retrieval


def test_boost_lists_focused_passages_sharing_words_with_the_question():
    pm, boost, _retrieval = _setup()
    plan = RetrievalPlan(query="What happened to turnout in Maine?")
    assert boost.provide(plan) == []                                   # nothing is a focus yet
    ResearchFocusService(pm).set_entity_focus("rcv")
    [hit] = boost.provide(plan)
    assert hit.artifact_id == "s1" and hit.score_breakdown == {"research_focus": 0.6667}          # 2 of 3 question words
    assert "research focus" in hit.retrieval_reason
    assert boost.provide(RetrievalPlan(query="turnout", allowed_source_ids=["other"])) == []


def test_boost_is_off_by_default_and_the_setting_changes_the_cache_key():
    pm, boost, retrieval = _setup(on=False)
    ResearchFocusService(pm).set_entity_focus("rcv")
    assert boost.provide(RetrievalPlan(query="turnout Maine")) == []
    boost.install(None)
    assert retrieval._provider_tokens() == {"research_focus": "off"}
    boost.policy_service.on = True
    assert retrieval._provider_tokens() == {"research_focus": "on"}
    revision = retrieval._provider_revision
    boost._changed(IntelligenceEvent.RESEARCH_FOCUS_CHANGED)
    assert retrieval._provider_revision == revision + 1


def test_reading_list_step_runs_the_service():
    pm, llm, service, _focus = _project()
    context = SimpleNamespace(project_manager=pm, llm_manager=llm, model_role_service=None,
                              artifact_service=service.artifact_service, is_aborted=lambda: False)
    output = ReadingListStep().execute(context, {"terms": ["RCV"], "max_span": 3})
    raw = getattr(output, "raw_value", None)
    raw = raw if raw is not None else output["raw_value"] if isinstance(output, dict) else output
    result = json.loads(raw)
    assert result["ranges"][0]["terms"] == [0] and result["matches"][0]["total"] == 3
    assert _terms("RCV, voter turnout", True) == [{"text": "RCV", "scope": "general", "threshold": None},
                                                  {"text": "voter turnout", "scope": "general", "threshold": None}]
