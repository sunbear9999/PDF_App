"""Brainstorm grounded in the Methodology Library: two model calls, everything between them deterministic.

1. The model names the research task and plans searches (structured, checked afterwards).
2. Papyrus searches the profile's documents and, if asked, the project's sources.
3. The model answers from the passages it was given; Papyrus checks every citation id.
Both calls use the main answer model with the same context size, so a small computer keeps one
model loaded instead of reloading it between the calls.
"""
from __future__ import annotations

from core.engine.action_model import ActionStep, AIActionBlueprint
from core.services.methodology.intent import plan_schema

BLUEPRINT_ID = "Methodology Brainstorm"
ANSWER_TOKENS, ANSWER_CONTEXT = 2400, 16384
PROGRESS = "progress"          # a status line while the step runs; the step's result is not shown
TARGET = "brainstorm_dock"


def _progress(step_id: str, step_type: str, text: str, output_key: str, target: str, **fields) -> ActionStep:
    return ActionStep(step_id=step_id, step_type=step_type, output_key=output_key, ui_format=PROGRESS,
                      ui_target=target, status_text=text, **fields)


def get_methodology_brainstorm_blueprint(pm=None, ui_target: str = TARGET, **_) -> AIActionBlueprint:
    from core.engine.default_blueprints import DefaultBlueprints
    plan = _progress(
        "plan_research_help", "LLM_QUERY", "Identifying your research goal", "methodology_plan_raw", ui_target,
        inputs={"query": "{prompt:Methodology Plan Query}", "prose_budget": True},
        prompt_key="Methodology Plan System", model_role="main_answer_model", output_schema=plan_schema(),
        llm_options={"temperature": 0.1, "num_predict": 400, "num_ctx": ANSWER_CONTEXT})
    evidence = _progress(
        "project_evidence", "RAG_SEARCH", "Retrieving project evidence", "project_context", ui_target,
        inputs={"queries": ["{query}"], "allowed_docs": "{active_rag_docs}", "tag_filters": "{active_rag_tags}",
                "tag_logic": "{active_rag_tag_logic}", "n_results": 8})
    steps = [
        _progress("choose_profile", "METHODOLOGY_PREPARE", "Opening the methodology profile", "methodology_ready",
                  ui_target, inputs={"profile_id": "{methodology_profile_id}"}),
        ActionStep(step_id="plan_router", step_type="BRANCH", output_key="plan_routed",
                   inputs={"logic": "state.get('methodology_plan_with_model') == True"}, if_true=[plan], if_false=[]),
        _progress("search_methodology", "METHODOLOGY_RETRIEVE", "Searching methodology sources",
                  "methodology_status", ui_target,
                  inputs={"question": "{query}", "plan_state_key": "methodology_plan_raw"}),
        ActionStep(step_id="evidence_router", step_type="BRANCH", output_key="evidence_routed",
                   inputs={"logic": "state.get('include_project_evidence') == True"},
                   if_true=[evidence], if_false=[]),
        _progress("pack_request", "METHODOLOGY_CONTEXT", "Preparing methodology-grounded guidance",
                  "methodology_request", ui_target, inputs={"evidence_state_key": "project_context"}),
        ActionStep(
            step_id="grounded_answer", step_type="LLM_QUERY", output_key="final_answer",
            inputs={"query_state_key": "methodology_request", "prose_budget": True, "keep_answer_open": True},
            required_context=["selected_nodes"], prompt_key="Methodology Synthesis System", required_prompt_keys=["Methodology Synthesis Query"],
            model_role="main_answer_model", ui_format="live_stream", ui_target=ui_target,
            conversation_role="assistant", status_text="Preparing methodology-grounded guidance",
            llm_options={"temperature": 0.4, "num_predict": ANSWER_TOKENS, "num_ctx": ANSWER_CONTEXT}),
        _progress("check_citations", "METHODOLOGY_CITATIONS", "Checking citations", "methodology_check", ui_target,
                  inputs={"answer_state_key": "final_answer"}, conversation_role="assistant"),
        ActionStep(
            step_id="manifest_update_router", step_type="BRANCH", output_key="manifest_routed",
            inputs={"logic": "state.get('allow_manifest_updates', False) == True"},
            if_true=[DefaultBlueprints.get_manifest_update_dispatch_step(
                user_key="query", answer_key="final_answer", ui_target=ui_target)], if_false=[]),
        ActionStep(
            step_id="graph_router", step_type="BRANCH", output_key="graph_routed",
            inputs={"logic": "state.get('output_workspace', False) == True"},
            if_true=DefaultBlueprints.get_board_change_steps("final_answer", "query", ui_target), if_false=[]),
    ]
    return AIActionBlueprint(
        name=BLUEPRINT_ID, description="Research planning grounded in the Methodology Library, with checked citations.",
        steps=steps)
