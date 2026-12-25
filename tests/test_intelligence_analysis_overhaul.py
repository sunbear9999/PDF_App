import json
from dataclasses import asdict
from types import SimpleNamespace

from core.engine.steps.intelligence_steps import (
    AnalysisOutputWriteStep,
    GraphEnrichmentValidateStep,
)
from core.models.intelligence_models import ArtifactRecord
from core.plugins.plugin_step_protocol import StepContext
from core.registries.analysis_mode_registry import (
    AnalysisModeRegistry,
    AnalysisModeSpec,
    builtin_analysis_modes,
)
from core.registries.blueprint_registry import build_default_blueprint_registry
from core.services.intelligence.analysis_mode_service import AnalysisModeService
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.deterministic_graph_analysis_service import (
    DeterministicGraphAnalysisService,
)
from core.services.intelligence.sentence_classifier_service import (
    SentenceClassifierService,
)
from core.services.extraction.sentence_segmentation_service import (
    SentenceSegmentationService,
)
from core.services.intelligence.grounded_argument_graph_service import (
    GroundedArgumentGraphService,
)
from tests.test_universal_intelligence_system import PM


def _scholarly_fixture():
    pm = PM()
    artifacts = ArtifactService(project_manager=pm)
    roles = ["claim", "reasoning", "methodology", "counterclaim", "limitation"]
    exact_by_id = {}
    for index in range(50):
        role = roles[index % len(roles)] if index < 32 else "evidence"
        section = f"Section {index % 5 + 1}"
        sentence_id = f"sentence:scholarly:{index}"
        text = (
            f"The paper's exact source passage {index} reports a measured "
            "comparison and explains its implication for the central argument."
        )
        exact_by_id[sentence_id] = text
        pm.db_intelligence.upsert_artifacts([
            ArtifactRecord(
                artifact_id=sentence_id,
                source_id="s1",
                artifact_type="sentence",
                storage_ref_type="sentences",
                storage_ref_id=str(index),
                exact_text=text,
                section_path=[section],
                locator={"page": index // 6 + 1, "char_start": index * 120},
                metadata={"stage": "claims", "class_label": role},
            ),
            ArtifactRecord(
                artifact_id=f"argument-unit:scholarly:{index}",
                source_id="s1",
                artifact_type="argument_unit",
                storage_ref_type="source_span",
                storage_ref_id=sentence_id,
                parent_artifact_id=sentence_id,
                exact_text=text,
                section_path=[section],
                locator={"page": index // 6 + 1, "char_start": index * 120},
                metadata={
                    "stage": "claims",
                    "argument_role": role,
                    "canonical_source_artifact_id": sentence_id,
                    "classifier_version": "fixture-1",
                },
                confidence=0.95,
            ),
        ])
    contract = next(
        mode.graph_contract for mode in builtin_analysis_modes()
        if mode.id == "argument_map"
    )
    envelope = DeterministicGraphAnalysisService(
        project_manager=pm, artifact_service=artifacts
    ).run(
        source_ids=["s1"], mode_id="argument_map",
        params={"analysis_graph_contract": contract},
    )
    return pm, artifacts, envelope, contract, exact_by_id


def _validation_context(pm, artifacts, contract, exact_by_id):
    aliases = {
        f"q{index + 1}": artifact_id
        for index, artifact_id in enumerate(exact_by_id)
    }
    return StepContext(
        project_manager=pm,
        artifact_service=artifacts,
        state={
            "analysis_mode_id": "argument_map",
            "analysis_mode_label": "Argument Map",
            "analysis_focus": "the central argument",
            "analysis_graph_contract": json.dumps(contract),
            "analysis_evidence_aliases": aliases,
            "analysis_allow_repair": True,
        },
    )


def test_standard_baseline_keeps_quotes_but_reports_unproven_connections_as_partial():
    pm, _artifacts, envelope, _contract, exact_by_id = _scholarly_fixture()
    baseline = envelope.output["argument_baseline"]
    quality = baseline["quality"]
    assert 20 <= quality["proposition_count"] <= 40
    assert 8 <= quality["evidence_count"] <= 24
    assert quality['branch_count'] == 0
    assert quality['semantic_relation_count'] == 0
    assert baseline['relations'] == []
    assert quality["section_count"] >= 4
    assert quality['connected'] is False
    assert quality['meets_requested_contract'] is False
    assert quality['limited_coverage'] is True
    evidence = [
        node for node in baseline["entities"]
        if node["analysis_role"] == "evidence"
    ]
    assert evidence
    for node in evidence:
        assert node["exact_text"] == exact_by_id[node["primary_evidence_id"]]
        assert node["locator"].get("page")
        assert node["section_path"]
        assert node["title"].lower() != "direct evidence"
        assert "Source passage" not in node["title"]
    assert pm.db_intelligence.list_artifacts(
        artifact_type="analysis_quote", limit=10
    ) == []


def test_pdf_line_wraps_are_reconstructed_and_cross_block_fragments_merge():
    blocks = [
        SimpleNamespace(
            block_id="b1", block_type="paragraph", page_num=0,
            section_path=["Results"],
            exact_text="Neuroinflammation can produce mood abnormali\u00ad\n",
        ),
        SimpleNamespace(
            block_id="b2", block_type="paragraph", page_num=0,
            section_path=["Results"],
            exact_text="ties and cognitive difficulties in vulnerable patients.",
        ),
    ]
    sentences = SentenceSegmentationService().segment(blocks, "paper")
    assert len(sentences) == 1
    assert sentences[0]["text"] == (
        "Neuroinflammation can produce mood abnormalities and cognitive "
        "difficulties in vulnerable patients."
    )
    assert sentences[0]["is_fragment"] is False
    assert [span["block_id"] for span in sentences[0]["source_spans"]] == [
        "b1", "b2",
    ]


def test_baseline_filters_fragments_and_preserves_methodology_root_role():
    rows = []
    values = [
        ("methodology", "The study uses a longitudinal microbial profiling framework to test the proposed pathway."),
        ("claim", "The paper argues that gut dysbiosis can increase vulnerability to suicidal behavior."),
        ("reasoning", "This pathway matters because inflammatory signaling can alter neurotransmission and plasticity."),
        ("evidence", "The reported cohort showed significantly elevated inflammatory markers in affected participants."),
        ("claim", "Methodology"),
        ("claim", "This sentence was cut off in the middle of an"),
        ("claim", "The remaining authors disclosed no potential conflicts of interest, financial or otherwise."),
    ]
    for index, (role, text) in enumerate(values):
        rows.append({
            "artifact_id": f"unit:{index}", "artifact_type": "argument_unit",
            "source_id": "s1", "exact_text": text,
            "section_path": ["Methods"], "locator": {"page": index},
            "metadata": {
                "argument_role": role,
                "canonical_source_artifact_id": f"sentence:{index}",
                "is_fragment": index == 5,
            },
            "confidence": 0.9,
        })
    graph = GroundedArgumentGraphService().build(
        rows, [], mode_id="argument_map", contract={"density": "focused"}
    )
    assert graph["entities"][0]["analysis_role"] == "methodology"
    texts = {node["text"] for node in graph["entities"]}
    assert "Methodology" not in texts
    assert not any("cut off" in text for text in texts)
    assert not any("conflicts of interest" in text for text in texts)


def test_short_source_scales_down_honestly_without_padding():
    pm = PM()
    artifacts = ArtifactService(project_manager=pm)
    for index, role in enumerate(("claim", "reasoning", "limitation", "evidence")):
        sentence_id = f"sentence:short:{index}"
        text = f"Short source passage {index} contains grounded {role} content."
        pm.db_intelligence.upsert_artifacts([
            ArtifactRecord(
                artifact_id=sentence_id, source_id="s1", artifact_type="sentence",
                storage_ref_type="sentences", storage_ref_id=str(index),
                exact_text=text, section_path=["Short section"],
                locator={"page": 1}, metadata={"class_label": role},
            ),
            ArtifactRecord(
                artifact_id=f"unit:short:{index}", source_id="s1",
                artifact_type="argument_unit", storage_ref_type="source_span",
                storage_ref_id=sentence_id, parent_artifact_id=sentence_id,
                exact_text=text, section_path=["Short section"],
                locator={"page": 1}, metadata={
                    "argument_role": role,
                    "canonical_source_artifact_id": sentence_id,
                },
            ),
        ])
    baseline = DeterministicGraphAnalysisService(
        project_manager=pm, artifact_service=artifacts
    ).run(source_ids=["s1"], mode_id="argument_map").output["argument_baseline"]
    assert baseline["quality"]["limited_coverage"] is True
    assert baseline["quality"]["proposition_count"] == 3
    assert baseline["quality"]["evidence_count"] == 1
    assert len(baseline["entities"]) == 4
    assert all("placeholder" not in node["text"].lower() for node in baseline["entities"])


def test_sparse_model_graph_requests_repair_and_returns_full_baseline():
    pm, artifacts, envelope, contract, exact_by_id = _scholarly_fixture()
    baseline = envelope.output["argument_baseline"]
    context = _validation_context(pm, artifacts, contract, exact_by_id)
    sparse = {
        "t": "Sparse prefix",
        "n": [
            {
                "i": f"n{index}", "r": "claim" if index == 0 else "reasoning",
                "l": f"Specific node {index}",
                "s": f"A specific but incomplete analytical statement {index}.",
                "q": [f"q{index + 1}"],
                "p": "" if index == 0 else "n0",
                "e": "" if index == 0 else "reasons",
            }
            for index in range(5)
        ],
        "x": [],
    }
    result = GraphEnrichmentValidateStep().execute(
        context,
        {
            "source_id": "s1", "graph": asdict(envelope),
            "enrichment": sparse, "attempt": "initial",
        },
    )
    graph = json.loads(result.raw_value)
    assert graph["quality"]["origin"] == "deterministic_baseline"
    assert graph["diagnostics"]["structured_model_output_valid"] is False
    assert graph["diagnostics"]["needs_repair"] is True
    assert graph["diagnostics"]["preserved_grounded_prefix"] is False
    assert {node["id"] for node in graph["entities"]} == {
        node["id"] for node in baseline["entities"]
    }


def test_invalid_repair_and_fabricated_alias_both_fall_back_without_third_call():
    pm, artifacts, envelope, contract, exact_by_id = _scholarly_fixture()
    context = _validation_context(pm, artifacts, contract, exact_by_id)
    fabricated = {
        "t": "Fabricated",
        "n": [{
            "i": "root", "r": "claim", "l": "Unsupported claim",
            "s": "This proposal cites an alias that was never supplied.",
            "q": ["q9999"], "p": "", "e": "",
        }],
        "x": [],
    }
    result = GraphEnrichmentValidateStep().execute(
        context,
        {
            "source_id": "s1", "graph": asdict(envelope),
            "enrichment": fabricated, "attempt": "repair",
        },
    )
    graph = json.loads(result.raw_value)
    assert graph["quality"]["origin"] == "deterministic_baseline"
    assert graph["quality"]["repair_attempted"] is True
    assert graph["quality"]["repair_required"] is False
    assert graph["diagnostics"]["needs_repair"] is False
    assert graph["suggestion_artifact_ids"] == []


def test_legacy_node_catalog_without_analytical_connections_keeps_partial_baseline():
    pm, artifacts, envelope, contract, exact_by_id = _scholarly_fixture()
    baseline = envelope.output["argument_baseline"]
    context = _validation_context(pm, artifacts, contract, exact_by_id)
    propositions = [
        node for node in baseline["entities"]
        if node["analysis_role"] != "evidence"
    ]
    raw_id = {node["id"]: f"n{index + 1}" for index, node in enumerate(propositions)}
    parents = {
        edge["source"]: (edge["target"], edge["type"].split(".")[-1])
        for edge in baseline["relations"]
        if edge["source"] in raw_id and edge["target"] in raw_id
    }
    nodes = []
    evidence_aliases = list(context.state["analysis_evidence_aliases"])
    for index, node in enumerate(propositions):
        parent, relation = parents.get(node["id"], ("", ""))
        nodes.append({
            "i": raw_id[node["id"]],
            "r": node["analysis_role"],
            "l": node["title"],
            "s": node["text"],
            "q": [evidence_aliases[32 + index % 18]],
            "p": raw_id.get(parent, ""),
            "e": relation,
        })
    result = GraphEnrichmentValidateStep().execute(
        context,
        {
            "source_id": "s1", "graph": asdict(envelope),
            "enrichment": {"t": "Grounded organization", "n": nodes, "x": []},
            "attempt": "initial",
        },
    )
    graph = json.loads(result.raw_value)
    assert graph['quality']['origin'] == 'deterministic_baseline'
    assert graph['quality']['model_overlay_valid'] is False
    assert graph['quality']['limited_coverage'] is True
    for node in graph["entities"]:
        if node["analysis_role"] == "evidence":
            assert node["exact_text"] == exact_by_id[node["primary_evidence_id"]]
            assert node["title"].lower() != "direct evidence"


def test_small_model_patch_enhances_complete_baseline_without_copying_graph():
    pm, artifacts, envelope, contract, exact_by_id = _scholarly_fixture()
    context = _validation_context(pm, artifacts, contract, exact_by_id)
    root = next(
        node for node in envelope.output["argument_baseline"]["entities"]
        if node["analysis_role"] != "evidence"
    )
    patch = {
        "t": "A concise grounded patch",
        "u": [{
            "i": root["id"],
            "l": "Central mechanism and implication",
            "s": (
                "The paper's central mechanism links its measured comparison "
                "to the broader argument."
            ),
            "p": "fabricated-parent",
            "e": "fabricated-relation",
        }],
        "x": [{
            "a": root["id"], "b": "fabricated-node",
            "r": "supports", "q": ["q9999"],
        }],
    }
    result = GraphEnrichmentValidateStep().execute(
        context,
        {
            "source_id": "s1", "graph": asdict(envelope),
            "enrichment": patch, "attempt": "initial",
        },
    )
    graph = json.loads(result.raw_value)
    assert graph["quality"]["origin"] == "enhanced"
    assert graph["diagnostics"]["needs_repair"] is False
    assert graph["quality"]["proposition_count"] >= 20
    assert any(
        node["title"] == "Central mechanism and implication"
        for node in graph["entities"]
    )


def test_baseline_only_projection_surfaces_the_grounded_graph():
    pm, artifacts, _, contract, _ = _scholarly_fixture()
    envelope = DeterministicGraphAnalysisService(
        project_manager=pm, artifact_service=artifacts
    ).run(
        source_ids=["s1"],
        mode_id="argument_map",
        params={
            "baseline_only": True,
            "analysis_graph_contract": contract,
        },
        persist=False,
    )
    baseline = envelope.output["argument_baseline"]
    assert envelope.output["entities"] == baseline["entities"]
    assert envelope.output["relations"] == baseline["relations"]
    assert envelope.output["complete_node_count"] == len(baseline["entities"])


def test_artifact_upserts_and_scoped_revisions_are_semantically_idempotent():
    pm = PM()
    record = ArtifactRecord(
        artifact_id="argument-unit:idempotent", source_id="s1",
        artifact_type="argument_unit", storage_ref_type="source_span",
        storage_ref_id="sentence:one", exact_text="A grounded claim.",
        metadata={"argument_role": "claim"},
    )
    pm.db_intelligence.upsert_artifact(record)
    first = pm.db_intelligence.get_artifact(record.artifact_id)
    first_signature = pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["argument"]
    )
    first_revision = pm.db_intelligence._conn.execute(
        "SELECT revision FROM intelligence_knowledge_revisions "
        "WHERE source_id='s1' AND family='argument'"
    ).fetchone()[0]
    pm.db_intelligence.upsert_artifact(record)
    second = pm.db_intelligence.get_artifact(record.artifact_id)
    second_revision = pm.db_intelligence._conn.execute(
        "SELECT revision FROM intelligence_knowledge_revisions "
        "WHERE source_id='s1' AND family='argument'"
    ).fetchone()[0]
    assert second["updated_at"] == first["updated_at"]
    assert second["payload_hash"] == first["payload_hash"]
    assert second_revision == first_revision
    assert pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["argument"]
    ) == first_signature


def test_superseding_removed_source_units_is_idempotent():
    pm = PM()
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="sentence:removed", source_id="s1",
        artifact_type="sentence", storage_ref_type="sentences",
        storage_ref_id="removed", exact_text="A stale split sentence fragment.",
    ))
    before = pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["structure"]
    )
    assert pm.db_intelligence.mark_artifact_ids_status(
        ["sentence:removed"], "superseded"
    ) == 1
    after = pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["structure"]
    )
    assert after != before
    assert pm.db_intelligence.get_artifact("sentence:removed")["status"] == "superseded"
    assert pm.db_intelligence.mark_artifact_ids_status(
        ["sentence:removed"], "superseded"
    ) == 0
    assert pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["structure"]
    ) == after
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="sentence:removed", source_id="s1",
        artifact_type="sentence", storage_ref_type="sentences",
        storage_ref_id="removed", exact_text="A stale split sentence fragment.",
    ))
    assert pm.db_intelligence.get_artifact("sentence:removed")["status"] == "complete"


def test_final_analysis_envelope_reports_actual_model_call_count():
    pm = PM()
    artifacts = ArtifactService(project_manager=pm)
    result = AnalysisOutputWriteStep().execute(
        StepContext(
            project_manager=pm,
            artifact_service=artifacts,
            state={"llm_prompt_trace": [{"step_id": "build"}, {"step_id": "repair"}]},
        ),
        {
            "mode": "argument_map", "result_kind": "graph",
            "output": {"entities": [], "relations": [], "quality": {"valid": True}},
            "doc_hash": "paper", "params_hash": "params",
        },
    )
    envelope = json.loads(result.raw_value)
    assert envelope["model_usage"]["call_count"] == 2
    assert envelope["diagnostics"]["model_call_count"] == 2


def test_warm_identical_analysis_returns_before_workflow_scheduling():
    pm = PM()
    registry = AnalysisModeRegistry()
    for mode in builtin_analysis_modes():
        registry.register(mode)

    class Signal:
        def __init__(self):
            self.calls = []

        def emit(self, *args):
            self.calls.append(args)

    bus = SimpleNamespace(
        workflow_action_requested=Signal(), analysis_result_changed=Signal()
    )
    service = AnalysisModeService(
        mode_registry=registry,
        blueprint_registry=build_default_blueprint_registry(),
        project_manager=pm,
        bus=bus,
    )
    params = {
        "doc_path": "/project/paper.pdf", "source_id": "s1",
        "allowed_source_ids": ["s1"], "analysis_focus": "central claim",
        "selected_model": "local-main", "analysis_detail_profile": "standard",
    }
    first = service.run("argument_map", params, target_id="analysis_tab")
    assert first["status"] == "dispatched"
    initial = bus.workflow_action_requested.calls[0][1].initial_state
    cached_output = {"mode_id": "argument_map", "quality": {"valid": True}}
    pm.db_intelligence.save_analysis_run(
        "argument_map", initial["params_hash"], initial["doc_hash"],
        cached_output, "s1",
    )
    second = service.run("argument_map", params, target_id="analysis_tab")
    assert second["status"] == "cached"
    assert second["result"] == cached_output
    assert len(bus.workflow_action_requested.calls) == 1


def test_cache_key_is_rebased_after_cold_preparation_changes_knowledge():
    pm = PM()
    artifacts = ArtifactService(project_manager=pm)
    registry = AnalysisModeRegistry()
    for mode in builtin_analysis_modes():
        registry.register(mode)

    class Signal:
        def __init__(self):
            self.calls = []

        def emit(self, *args):
            self.calls.append(args)

    bus = SimpleNamespace(
        workflow_action_requested=Signal(), analysis_result_changed=Signal()
    )
    service = AnalysisModeService(
        mode_registry=registry,
        blueprint_registry=build_default_blueprint_registry(),
        project_manager=pm, bus=bus,
    )
    params = {
        "doc_path": "/project/paper.pdf", "source_id": "s1",
        "allowed_source_ids": ["s1"], "analysis_focus": "central claim",
        "selected_model": "local-main", "analysis_detail_profile": "standard",
    }
    assert service.run("argument_map", params)["status"] == "dispatched"
    state = dict(bus.workflow_action_requested.calls[0][1].initial_state)
    old_hash = state["params_hash"]
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="argument-unit:cold", source_id="s1",
        artifact_type="argument_unit", storage_ref_type="source_span",
        storage_ref_id="cold", exact_text="A newly prepared grounded claim.",
        metadata={"argument_role": "claim"},
    ))
    AnalysisOutputWriteStep().execute(
        StepContext(
            project_manager=pm, artifact_service=artifacts, state=state
        ),
        {
            "mode": "argument_map", "result_kind": "graph",
            "artifact_type": "analysis_result",
            "output": {"entities": [], "relations": [], "quality": {"valid": True}},
            "source_id": "s1", "params_hash": old_hash,
            "doc_hash": state["doc_hash"],
        },
    )
    assert state["params_hash"] != old_hash
    second = service.run("argument_map", params)
    assert second["status"] == "cached"
    assert len(bus.workflow_action_requested.calls) == 1


def test_unrelated_source_changes_do_not_invalidate_scoped_signature():
    pm = PM()
    pm._sources.append({
        "id": "s2", "path": "/project/other.pdf",
        "source_type": "pdf", "title": "Other",
    })
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="argument-unit:s1", source_id="s1",
        artifact_type="argument_unit", storage_ref_type="source_span",
        storage_ref_id="s1", exact_text="Source one claim.",
        metadata={"argument_role": "claim"},
    ))
    signature = pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["argument"]
    )
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="argument-unit:s2", source_id="s2",
        artifact_type="argument_unit", storage_ref_type="source_span",
        storage_ref_id="s2", exact_text="Unrelated source claim.",
        metadata={"argument_role": "claim"},
    ))
    assert pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["argument"]
    ) == signature


def test_classifier_distinguishes_roles_and_keeps_ambiguous_prose_unknown():
    classifier = SentenceClassifierService(model_dir="/definitely/missing")
    results = classifier.classify(
        [
            "We propose a framework that should improve contextual evaluation.",
            "Because local comparisons expose divergence, the score explains bias.",
            "The experiment measured 84.2 percent accuracy on 500 samples.",
            "However, the method cannot represent every local context.",
            "The document contains several paragraphs about the topic.",
        ],
        contexts=[
            {"section_path": ["Introduction"]},
            {"section_path": ["Discussion"]},
            {"section_path": ["Results"]},
            {"section_path": ["Limitations"]},
            {"section_path": ["Background"]},
        ],
    )
    assert [item["label"] for item in results] == [
        "claim", "reasoning", "evidence", "limitation", "unknown",
    ]
    assert all(set(item["scores"]) >= {
        "claim", "reasoning", "evidence", "unknown"
    } for item in results)


def test_saved_templates_become_typed_custom_modes_and_invalid_contracts_fail():
    registry = AnalysisModeRegistry()
    registry.sync_saved_templates([{
        "id": "policy-map", "name": "Policy Map",
        "instructions": "Track claims, reasons, and quoted support.",
        "node_types": [], "relation_types": [], "limits": {},
    }])
    mode = registry.get("custom:policy-map")
    assert mode is not None
    assert mode.graph_contract["density"] == "standard"
    assert mode.graph_contract["requires_exact_quotes"] is True
    assert mode.model_call_budget.max_calls == 2
    try:
        registry.register(AnalysisModeSpec(
            id="bad", label="Bad", description="", result_kind="graph",
            graph_contract={"node_types": ["claim"], "relation_types": []},
        ))
    except ValueError as exc:
        assert "relation_types" in str(exc)
    else:
        raise AssertionError("invalid graph mode should fail registration")
