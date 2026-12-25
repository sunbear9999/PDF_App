"""Steps of the methodology-grounded Brainstorm (see blueprints/methodology_brainstorm.py).

``METHODOLOGY_PREPARE`` picks the profile, ``METHODOLOGY_RETRIEVE`` turns the model's plan into
checked searches and finds passages, ``METHODOLOGY_CONTEXT`` packs whole passages into the
second request, and ``METHODOLOGY_CITATIONS`` checks the answer's ids and shows the sources.
None of them calls a chat model.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List

from core.engine.steps.base_step import BaseStep
from core.plugins.plugin_step_protocol import StepContext
from core.services.knowledge import project_manifest
from core.services.methodology import citations, grounding, intent
from core.utils.context_budget import estimate_tokens

MAX_PASSAGES = 12
TOKENS_PER_PASSAGE = 330
MAX_HEADINGS_CHARS = 1400
MIN_PLANNING_CONTEXT = 3000          # below this the planning request does not fit: rules choose the searches
SYSTEM_ALLOWANCE_TOKENS = 120        # notes the LLM step appends to the system prompt
SYNTHESIS_PROMPT, SYNTHESIS_REQUEST = "Methodology Synthesis System", "Methodology Synthesis Query"
UNAVAILABLE, NOT_NEEDED, INSUFFICIENT, GROUNDED = "unavailable", "not_needed", "insufficient", "grounded"


def _service(context: StepContext) -> Any:
    return getattr(context, "methodology_service", None)


class MethodologyPrepareStep(BaseStep):
    step_type = "METHODOLOGY_PREPARE"
    label = "Choose Methodology Profile"
    category = "Methodology"
    description = "Pick the methodology profile (conversation, project, then app default) and list what its books cover."
    input_schema = {"profile_id": {"type": "string", "label": "Profile id (empty = project or app default)"}}
    output_schema = {"methodology_ready": {"type": "boolean", "label": "The profile has usable documents"}}

    def execute(self, context: StepContext, inputs: dict):
        service = _service(context)
        profile = service.active_profile(str(inputs.get("profile_id") or "")) if service else None
        ready = bool(profile and profile["usable"])
        headings = service.headings(profile, MAX_HEADINGS_CHARS) if ready else []
        return self.build_result(ready, state_updates={
            "methodology_ready": ready,
            "methodology_plan_with_model": ready and _context_limit(context) >= MIN_PLANNING_CONTEXT,
            "methodology_profile": {k: profile[k] for k in ("id", "name", "guidance", "fell_back")} if profile else {},
            "methodology_headings": "\n".join(headings), "methodology_heading_words": headings,
            "methodology_stage_ids": ", ".join(s.id for s in service.stages.all()) if service else "",
            "methodology_history": citations.without_markers(str(context.state.get("chat_history") or "")).strip()})


class MethodologyRetrieveStep(BaseStep):
    step_type = "METHODOLOGY_RETRIEVE"
    label = "Search Methodology Library"
    category = "Methodology"
    description = "Check the research plan and find guidance in the chosen profile's documents only."
    input_schema = {
        "question": {"type": "string", "label": "The user's question", "required": True},
        "plan_state_key": {"type": "string", "label": "State key of the model's plan"},
        "max_passages": {"type": "integer", "label": "Most passages to use"},
    }
    output_schema = {"methodology_status": {"type": "string", "label": "grounded, insufficient, not_needed or unavailable"}}

    def execute(self, context: StepContext, inputs: dict):
        service, state = _service(context), context.state
        question = str(state.get("query") or inputs.get("question") or "")
        if service is None or not state.get("methodology_ready"):
            return self._finish(UNAVAILABLE, {}, [], {})
        raw = state.get(str(inputs.get("plan_state_key") or "methodology_plan_raw"))
        plan = intent.build_plan(raw, question, _words(state.get("methodology_heading_words")), service.stages)
        if not plan.needed:
            return self._finish(NOT_NEEDED, plan.to_dict(), [], {})
        profile = service.profiles.get((state.get("methodology_profile") or {}).get("id", ""))
        limit = max(1, min(MAX_PASSAGES, int(inputs.get("max_passages") or MAX_PASSAGES),
                           _room(context) // TOKENS_PER_PASSAGE))
        found = service.retriever.retrieve(profile or {}, plan, limit, context.is_aborted)
        details = {"mode": found.mode, "note": found.note, "second_pass": found.second_pass,
                   "unanswered": found.unanswered}
        return self._finish(GROUNDED if found.passages else INSUFFICIENT, plan.to_dict(), found.passages, details)

    def _finish(self, status: str, plan: Dict[str, Any], passages: List[Dict[str, Any]], details: Dict[str, Any]):
        return self.build_result(status, state_updates={
            "methodology_status": status, "methodology_plan": plan, "methodology_passages": passages,
            "methodology_search": details})


class MethodologyContextStep(BaseStep):
    step_type = "METHODOLOGY_CONTEXT"
    label = "Pack Grounded Request"
    category = "Methodology"
    description = "Fit whole methodology passages (M1…) and project evidence (P1…) into the answer request."
    input_schema = {"evidence_state_key": {"type": "string", "label": "State key of the project search result"}}
    output_schema = {"methodology_request": {"type": "string", "label": "The finished request"}}

    def execute(self, context: StepContext, inputs: dict):
        state, prompts = context.state, context.prompt_manager
        template = prompts.get_prompt(SYNTHESIS_REQUEST) if prompts else ""
        if not template:
            raise KeyError(f"Required Prompt Manager key is unavailable: {SYNTHESIS_REQUEST}")
        plan, profile = state.get("methodology_plan") or {}, state.get("methodology_profile") or {}
        status = state.get("methodology_status")
        note = _note(prompts, status, (state.get("methodology_search") or {}).get("unanswered") or [])
        fields = {
            "question": str(state.get("query") or ""), "history": str(state.get("methodology_history") or ""),
            "manifest": project_manifest.render(state.get("project_manifest")), "task": plan.get("task", "") or "(not analysed)",
            "stages": ", ".join(plan.get("stage_labels") or []) or "(none)", "note": note or "",
            "guidance": str(profile.get("guidance") or "")[:grounding.MAX_GUIDANCE_CHARS] or "(none)"}
        packed = grounding.assemble(template, fields, list(state.get("methodology_passages") or []),
                                    self._evidence(state, str(inputs.get("evidence_state_key") or "project_context")),
                                    _room(context))
        if status == GROUNDED and not packed.methodology:
            status = INSUFFICIENT
        return self.build_result(packed.request, state_updates={
            "methodology_request": packed.request, "methodology_status": status,
            "methodology_supplied": packed.methodology, "methodology_evidence": packed.project,
            "methodology_left_out": packed.left_out})

    @staticmethod
    def _evidence(state: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
        from core.services.intelligence import context_sources
        return context_sources.blocks(str(state.get(key) or ""), state.get(context_sources.STATE_KEY))


class MethodologyCitationsStep(BaseStep):
    step_type = "METHODOLOGY_CITATIONS"
    label = "Check Methodology Citations"
    category = "Methodology"
    description = "Keep only citation ids Papyrus supplied, check quoted wording, and show the sources used."
    input_schema = {"answer_state_key": {"type": "string", "label": "State key of the answer"}}
    output_schema = {"methodology_sources": {"type": "json", "label": "Cited and supplied passages"}}

    def execute(self, context: StepContext, inputs: dict):
        state = context.state
        key = str(inputs.get("answer_state_key") or "final_answer")
        cards = [*(state.get("methodology_supplied") or []), *(state.get("methodology_evidence") or [])]
        texts = {card["label"]: card["text"] for card in cards}
        answer, cited, rejected = citations.validate(str(state.get(key) or ""), texts)
        plan, profile, search = (state.get(k) or {} for k in ("methodology_plan", "methodology_profile", "methodology_search"))
        payload = {
            "type": "methodology_sources", "attach_to_previous": True, "status": state.get("methodology_status"),
            "profile": {k: profile.get(k, "") for k in ("id", "name", "fell_back")},
            "plan": {k: plan.get(k) for k in ("task", "stage_labels", "searches", "planned_by")},
            "search": {k: search.get(k) for k in ("mode", "note", "second_pass", "unanswered")},
            "cited": [card for label in cited for card in cards if card["label"] == label],
            "supplied": [card for card in cards if card["label"] not in cited],
            "rejected": rejected, "misquoted": citations.unmatched_quotes(answer, texts),
        }
        summary = {"cited": cited, "rejected": rejected, "status": payload["status"]}
        return self.build_result(json.dumps(summary), state_updates={key: answer, "methodology_sources": payload},
                                 ui_payloads=[{"type": "replace_stream_text", "text": answer}, payload,
                                              {"type": "hide_status"}])


def _note(prompts: Any, status: Any, unanswered: List[str]) -> str:
    """Tell the model what the books do not cover, so the answer can say it too."""
    if status != GROUNDED:
        return prompts.get_prompt(f"Methodology Note - {status}") or ""
    template = prompts.get_prompt("Methodology Note - partial") or ""
    return template.replace("{topics}", "; ".join(unanswered)) if unanswered else ""


def _words(headings: Any) -> List[str]:
    import re
    return [w for heading in headings or [] for w in re.findall(r"[^\W\d_]{4,}", str(heading))]


def _context_limit(context: StepContext) -> int:
    """The context size the LLM step will use for the main answer model."""
    from core.engine.blueprints.methodology_brainstorm import ANSWER_CONTEXT
    limit, roles = 8192, context.model_role_service
    if roles:
        try:
            model = roles.resolve_role("main_answer_model") or context.state.get("selected_model", "")
            limit = int(roles.max_context_tokens_for_model(model, role="main_answer_model"))
        except Exception:
            pass
    return min(limit, ANSWER_CONTEXT)


def _room(context: StepContext) -> int:
    """Tokens for the whole user message of the answer request, on the selected model."""
    from core.engine.blueprints.methodology_brainstorm import ANSWER_TOKENS
    limit, prompts = _context_limit(context), context.prompt_manager
    system = sum(estimate_tokens(prompts.get_prompt(key) or "") for key in
                 (SYNTHESIS_PROMPT, "Format Enforcer - Live Stream")) if prompts else 0
    cards = estimate_tokens(str(context.state.get("selected_nodes") or "")) if context.state.get("include_selected_nodes") else 0
    return max(400, limit - min(ANSWER_TOKENS, limit // 3) - system - cards - SYSTEM_ALLOWANCE_TOKENS)


STEPS = (MethodologyPrepareStep, MethodologyRetrieveStep, MethodologyContextStep, MethodologyCitationsStep)

__all__ = ["STEPS", *(step.__name__ for step in STEPS)]
