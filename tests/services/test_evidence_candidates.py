"""Find Evidence service: one retrieval pass, filtered into readable candidate passages."""
from core.models.intelligence_models import RetrievalPlan, RetrievalResult
from core.services.knowledge.evidence_candidates import PASSAGE_TYPES, EvidenceCandidateService

LONG = "Benchmarks improved by six points after the training set was enlarged."


class FakeEncoder:
    def __init__(self, available, scores=None):
        self.available, self.scores, self.calls = available, scores or {}, []

    def is_available(self):
        return self.available

    def score(self, query, passages):
        self.calls.append(list(passages))
        return [self.scores.get(text[:12], 0.0) for text in passages]


class FakeRetrieval:
    def __init__(self, rows, encoder=None):
        self.rows, self.cross_encoder, self.plans = rows, encoder, []
        self.project_manager = type("PM", (), {"list_sources": lambda _self: [{"id": "s1", "path": "/p/a.pdf"}]})()
        self.db = object()

    def build_plan(self, query, **kwargs):
        self.kwargs = kwargs
        return RetrievalPlan(query=query, artifact_types=kwargs["artifact_types"], max_results=kwargs["max_results"])

    def retrieve(self, plan):
        self.plans.append(plan)
        return list(self.rows)


def _row(artifact_id, text, **extra):
    return RetrievalResult(artifact_id=artifact_id, artifact_type="sentence", source_id="s1", source_title="A",
                           locator={"page": 4}, exact_text=text, score=0.5, **extra)


def test_candidates_are_filtered_deduplicated_and_located():
    rows = [_row("a1", LONG, score_breakdown={"embedding": 0.9, "cross_encoder": 2.0}),
            _row("a2", "  " + LONG.upper() + " "),              # same passage, other artifact
            _row("a3", "Too short."),
            _row("a4", "Claims about training data should be read with the dataset cutoff in mind."),
            _row("a5", "Models generalise across domains when pretrained broadly enough today.")]
    encoder = FakeEncoder(True, {"Claims about": 4.0, LONG[:12]: -1.5})
    retrieval = FakeRetrieval(rows, encoder)
    result = EvidenceCandidateService(retrieval).find(
        "Models generalise across domains when pretrained broadly enough today.", board_artifact_ids=["a4"], limit=5)
    ids = [item["artifact_id"] for item in result["items"]]
    assert ids == ["a4", "a1"]                     # reranked; duplicate, fragment and the card's own text dropped
    assert len(encoder.calls[0]) == 2              # the filtered pool is scored once
    assert retrieval.kwargs["use_reranker"] is False
    first, second = result["items"]
    assert first["rerank_score"] == 4.0 and first["on_board"] is True   # on the board: flagged, not hidden
    assert second["page"] == 4 and second["source_path"] == "/p/a.pdf" and second["on_board"] is False
    assert result["reranker"] == "cross-encoder" and result["searched"] == 5


def test_plan_asks_for_passages_and_reranks_the_whole_pool():
    retrieval = FakeRetrieval([], FakeEncoder(False))
    result = EvidenceCandidateService(retrieval).find("Does pretraining help?", limit=4)
    plan = retrieval.plans[0]
    assert retrieval.kwargs["artifact_types"] == PASSAGE_TYPES and retrieval.kwargs["graph_expansion"] == 0
    assert plan.max_results == 12 and retrieval.kwargs["use_reranker"] is True   # lexical rerank in retrieval
    assert result == {"query": "Does pretraining help?", "items": [], "searched": 0, "by_meaning": False,
                      "reranker": "lexical"}


def test_meaning_first_falls_back_to_words():
    by_word, by_meaning = _row("a1", LONG, score_breakdown={"keyword": 1.0}), _row("a2", LONG, score_breakdown={"embedding": 1.0})
    retrieval = FakeRetrieval([by_word, by_meaning])
    result = EvidenceCandidateService(retrieval).find("benchmark gains", meaning_first=True)
    assert [item["artifact_id"] for item in result["items"]] == ["a2"] and result["by_meaning"]
    assert [plan.use_keyword for plan in retrieval.plans] == [False]
    retrieval = FakeRetrieval([by_word])
    result = EvidenceCandidateService(retrieval).find("benchmark gains", meaning_first=True)
    assert [item["artifact_id"] for item in result["items"]] == ["a1"] and not result["by_meaning"]
    assert [plan.use_keyword for plan in retrieval.plans] == [False, True]


def test_empty_query_does_not_search():
    retrieval = FakeRetrieval([_row("a1", LONG)])
    assert EvidenceCandidateService(retrieval).find("  ")["items"] == []
    assert retrieval.plans == []


def test_failed_model_keeps_fusion_order():
    rows = [_row("a1", LONG), _row("a2", "Second passage that is long enough to be shown here.")]
    result = EvidenceCandidateService(FakeRetrieval(rows, FakeEncoder(True))).find("benchmark gains")
    assert [i["artifact_id"] for i in result["items"]] == ["a1", "a2"] and result["reranker"] == "lexical"


def test_limit_caps_items():
    rows = [_row(f"a{i}", f"{LONG} Variant number {i} of this passage.") for i in range(10)]
    result = EvidenceCandidateService(FakeRetrieval(rows)).find("benchmark gains", limit=3)
    assert len(result["items"]) == 3


def test_overlapping_passages_keep_the_best_ranked():
    block = "\u25cf\u200b Distillation allows Chinese companies to recapture about half of the US lead."
    rows = [_row("blk", block + " Further text follows in the same block."),
            _row("arg", "Distillation allows Chinese companies to recapture about half of the US lead."),
            _row("other", LONG)]
    encoder = FakeEncoder(True, {"Distillation": 5.0, block[:12]: 1.0, LONG[:12]: 0.5})
    result = EvidenceCandidateService(FakeRetrieval(rows, encoder)).find("role of distillation")
    assert [i["artifact_id"] for i in result["items"]] == ["arg", "other"]
