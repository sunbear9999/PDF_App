from core.services.intelligence.discourse_relation_scorer import UNRELATED, score_relation
from core.services.intelligence.producers.graph_seeds_producer import GraphSeedsProducer, _by_section, _candidates


def _unit(identity, role, text, offset):
    return {"artifact_id": identity, "metadata": {"argument_role": role}, "exact_text": text,
            "locator": {"page": 0, "block_id": "s_p0_b1", "char_start": offset}}


def test_no_marker_signal_is_not_support():
    relation, confidence = score_relation(
        "Testaments list houses and tools.", "Houses and tools were inherited by sons.", "reasoning", "claim")
    assert (relation, confidence) == (UNRELATED, 0.0)


def test_marker_signal_still_scores():
    relation, confidence = score_relation(
        "The census records show a decline.", "The population fell.", "evidence", "claim")
    assert relation == "supports" and confidence > 0.5


class _AsymmetricNli:
    """Entails only when the supporting unit is the premise."""

    def __init__(self):
        self.pairs = []

    def is_available(self):
        return True

    def score_pairs(self, pairs):
        self.pairs.extend(pairs)
        return [{"label": "entailment" if premise.startswith("Heirs") else "neutral", "confidence": 0.9}
                for premise, _hypothesis in pairs]


def test_nli_rescoring_uses_supporter_as_premise():
    units = [_unit("claim", "claim", "Claim: households were large.", 0),
             _unit("evidence", "evidence", "Heirs: wills name many heirs.", 50)]
    candidates = _candidates(_by_section(units))
    nli = _AsymmetricNli()
    GraphSeedsProducer(None, None, nli)._rescore_uncertain(candidates)
    assert nli.pairs == [("Heirs: wills name many heirs.", "Claim: households were large.")]
    assert candidates[0]["relation"] == "supports" and candidates[0]["scorer"] == "onnx_nli"


def test_unscored_pairs_are_never_published_without_nli():
    units = [_unit("claim", "claim", "Households were large.", 0),
             _unit("evidence", "evidence", "Wills name many heirs.", 50)]
    candidates = _candidates(_by_section(units))
    GraphSeedsProducer(None, None, None)._rescore_uncertain(candidates)
    assert all(c["confidence"] < 0.65 for c in candidates)
