"""Ontology v2 channels: rebuttal, supersedes, scope, gaps, question completeness, outlines,
suggested status, aliases and Smart connect ranking."""
import time

from core.models.ontology_model import EntityType as E, RelationType as R
from core.ontology import connect_suggestions
from core.ontology import rollup_contract as C
from core.ontology.aliases import normalize_entity, normalize_relation
from core.ontology.core_entities_v2 import benchmark_headline, benchmark_is_better
from core.ontology.registry import OntologyRegistry
from core.ontology.rollups import RollupIndex
from tests.services.test_evidence_rollups import _counter_case, _entity, _metrics, _rel


def test_rebuttal_weakens_what_a_counterargument_passes_on_but_keeps_counts():
    entities, relations = _counter_case()
    before = _metrics(entities, relations, "C")
    entities.append(_entity("R", "entity.claim", text="Rebuttal"))
    relations.append(_rel("R", "X", R.REBUTS.value, strength=0.8))
    after = _metrics(entities, relations, "C")
    assert after[C.METRIC_AGAINST] == before[C.METRIC_AGAINST] == 3
    assert after[C.METRIC_CONFIDENCE] > before[C.METRIC_CONFIDENCE]
    assert _metrics(entities, relations, "X")[C.METRIC_REBUTTALS] == 1


def test_steelman_only_counts():
    entities, relations = _counter_case()
    before = _metrics(entities, relations, "C")
    entities.append(_entity("S", "entity.claim"))
    relations.append(_rel("S", "X", R.REBUTS.value, mode="steelman"))
    after = _metrics(entities, relations, "C")
    assert after[C.METRIC_CONFIDENCE] == before[C.METRIC_CONFIDENCE]
    assert _metrics(entities, relations, "X")[C.METRIC_STEELMANS] == 1


def test_superseded_evidence_leaves_counts_unless_toggled_off():
    entities = [_entity("C", "entity.claim"), _entity("old", E.BENCHMARK.value, metric="acc", value="80"),
                _entity("new", E.BENCHMARK.value, metric="acc", value="87")]
    relations = [_rel("old", "C", R.SUPPORTS.value), _rel("new", "C", R.SUPPORTS.value), _rel("new", "old", R.SUPERSEDES.value)]
    assert _metrics(entities, relations, "C")[C.METRIC_FOR] == 1
    assert _metrics(entities, relations, "old")[C.METRIC_SUPERSEDED_BY]
    relations[-1].properties["exclude_from_rollups"] = False
    assert _metrics(entities, relations, "C")[C.METRIC_FOR] == 2


def test_assumptions_scope_a_claim_and_their_status_follows_their_evidence():
    entities = [_entity("C", "entity.claim"), _entity("a1", E.ASSUMPTION.value), _entity("a2", E.ASSUMPTION.value),
                _entity("a3", E.ASSUMPTION.value, status="supported"), _entity("q", pdf_path="/d.pdf")]
    relations = [_rel("a1", "C", R.SCOPES.value), _rel("a2", "C", R.SCOPES.value), _rel("a3", "C", R.SCOPES.value),
                 _rel("q", "a2", R.CONTRADICTS.value)]
    metrics = _metrics(entities, relations, "C")
    assert (metrics[C.METRIC_ASSUMPTIONS], metrics[C.METRIC_UNVERIFIED], metrics[C.METRIC_VIOLATED]) == (3, 1, 1)
    assert _metrics(entities, relations, "a2")[C.METRIC_ASSUMPTION_STATUS] == "violated"
    assert metrics[C.METRIC_SUGGESTED_STATUS] == "contested"


def test_open_gaps_and_resolved_gaps():
    entities = [_entity("C", "entity.claim"), _entity("g1", E.GAP.value), _entity("g2", E.GAP.value, resolved=True),
                _entity("Q", E.QUESTION.value)]
    relations = [_rel("g1", "C", R.BLOCKS.value), _rel("g2", "C", R.BLOCKS.value), _rel("Q", "C", R.BLOCKS.value)]
    assert _metrics(entities, relations, "C")[C.METRIC_GAPS] == 2  # g1 and the unanswered question


def test_question_completeness_with_blocking_and_non_blocking_followups():
    entities = [_entity(k, E.QUESTION.value) for k in ("P", "F1", "F2", "F3")] + [
        _entity("a", "entity.claim", pdf_path="/a.pdf"), _entity("b", pdf_path="/b.pdf"), _entity("c", "entity.claim")]
    relations = [
        _rel("a", "P", R.ANSWERS.value, completeness=0.9),
        _rel("b", "F1", R.ANSWERS.value, completeness=0.3),
        _rel("c", "F2", R.ANSWERS.value, completeness=1.0),
        _rel("F1", "P", R.FOLLOW_UP.value, blocks_parent_completion=True),
        _rel("F2", "P", R.FOLLOW_UP.value, blocks_parent_completion=False),
        _rel("F3", "P", R.FOLLOW_UP.value, relation_direction="related"),
    ]
    metrics = _metrics(entities, relations, "P")
    assert metrics[C.METRIC_COMPLETENESS] == 0.3  # capped by the blocking follow-up at 30 %
    assert metrics[C.METRIC_BLOCKING] == 1 and metrics[C.METRIC_FOLLOWUPS] == "1/2"
    assert metrics[C.METRIC_ANSWER_CLAIMS] == 1 and metrics[C.METRIC_SOURCES] == 1
    relations[3].properties["blocks_parent_completion"] = False
    assert _metrics(entities, relations, "P")[C.METRIC_COMPLETENESS] == 0.9


def test_sufficiency_scales_answers_and_reversed_follow_up_direction_is_read():
    entities = [_entity("P", E.QUESTION.value), _entity("K", E.QUESTION.value), _entity("a", "entity.claim")]
    relations = [_rel("a", "P", R.ANSWERS.value, completeness=1.0, sufficiency="conditional"),
                 _rel("P", "K", R.FOLLOW_UP.value, relation_direction=C.DIRECTION_TARGET_FOLLOWS, blocks_parent_completion=True)]
    metrics = _metrics(entities, relations, "P")
    assert metrics[C.METRIC_COMPLETENESS] == 0.0 and metrics[C.METRIC_BLOCKING] == 1
    relations.pop()
    assert _metrics(entities, relations, "P")[C.METRIC_COMPLETENESS] == 0.8


def test_section_outline_is_ordered_with_counts():
    entities = [_entity("S", E.SECTION.value, title="Results"), _entity("c1", "entity.claim", text="Second"),
                _entity("c2", "entity.claim", text="First"), _entity("q", pdf_path="/x.pdf"), _entity("k", pdf_path="/y.pdf")]
    relations = [_rel("c1", "S", R.SYNTHESIZES.value, order=2), _rel("c2", "S", R.SYNTHESIZES.value, order=1),
                 _rel("q", "c1", R.SUPPORTS.value), _rel("k", "c2", R.CRITIQUES.value)]
    metrics = _metrics(entities, relations, "S")
    assert [row["node_id"] for row in metrics[C.METRIC_OUTLINE]] == ["c2", "c1"]
    # the critic's document counts as a source used by the section, like on a claim's own badge
    assert metrics[C.METRIC_ANSWER_CLAIMS] == 2 and metrics[C.METRIC_SOURCES] == 2 and metrics["unresolved_critiques"] == 1


def test_suggested_status_never_changes_the_users_value():
    entities = [_entity("C", "entity.claim", epistemic_status="settled"), _entity("q", pdf_path="/a.pdf")]
    relations = [_rel("q", "C", R.SUPPORTS.value)]
    metrics = _metrics(entities, relations, "C")
    assert metrics[C.METRIC_SUGGESTED_STATUS] == "supported" and entities[0].properties["epistemic_status"] == "settled"


def test_benchmark_headline():
    assert benchmark_headline({"value": "87.2", "units": "%", "baseline": "81"}) == "87.2 % vs 81 (+6.2)"
    assert benchmark_headline({"value": ""}) == ""
    assert benchmark_is_better({"value": 2, "baseline": 3, "higher_is_better": False}) is True


def test_aliases_leave_unknown_types_and_current_types_alone():
    props = {"a": 1}
    assert normalize_entity("entity.plugin_thing", props) == ("entity.plugin_thing", props, False)
    assert normalize_entity("entity.claim", props) == ("entity.claim", props, False)
    assert normalize_relation("relation.supports", props) == ("relation.supports", props, False)
    kind, new, changed = normalize_relation("relation.follow_up", {"relation_direction": "related"})
    assert not changed


def test_smart_connect_ranks_the_usual_moves_first():
    registry = OntologyRegistry()
    assert connect_suggestions.suggest(registry, E.QUOTE.value, E.CLAIM.value)[:3] == [R.SUPPORTS.value, R.CONTRADICTS.value, R.CRITIQUES.value]
    assert connect_suggestions.suggest(registry, E.CLAIM.value, E.QUESTION.value)[0] == R.ANSWERS.value
    assert connect_suggestions.suggest(registry, E.QUESTION.value, E.QUESTION.value)[0] == R.FOLLOW_UP.value
    assert connect_suggestions.suggest(registry, E.GAP.value, E.CLAIM.value)[0] == R.BLOCKS.value
    ranked = connect_suggestions.suggest(registry, E.QUOTE.value, E.CLAIM.value)
    assert ranked[-1] == R.BASIC.value and R.REFUTES.value not in ranked and len(ranked) == len(set(ranked))


def test_pickers_hide_deprecated_types():
    registry = OntologyRegistry()
    entity_keys = {bp.type_key for bp in registry.pickable_entities()}
    assert E.COUNTERARGUMENT.value not in entity_keys and E.EVIDENCE.value not in entity_keys
    assert {E.ASSUMPTION.value, E.BENCHMARK.value, E.SECTION.value, E.GAP.value} <= entity_keys
    assert {p.label for p in registry.all_presets()} == {"Counterargument", "Reasoning"}
    assert all(any(f.key == "description" for f in bp.fields) for bp in registry.all_relations())


def test_channels_stay_linear_on_2000_nodes():
    from core.models.ontology_model import EntityModel, RelationModel
    entities = {f"q{i}": EntityModel(id=f"q{i}", entity_type=E.QUESTION.value, properties={}, state={}) for i in range(2000)}
    relations = [RelationModel(id=f"f{i}", source_id=f"q{i}", target_id=f"q{i - 1}", relation_type=R.FOLLOW_UP.value,
                               properties={"blocks_parent_completion": True}) for i in range(1, 2000)]
    start = time.perf_counter()
    index = RollupIndex(relations, entities.get, OntologyRegistry())
    for entity in entities.values():
        index.summarize(entity)
    assert time.perf_counter() - start < 2.0
