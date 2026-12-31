"""Workflow steps for artifact-aware intelligence services."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, is_dataclass, replace
from typing import Any, List

from core.engine.steps.base_step import BaseStep
from core.models.intelligence_models import RetrievalPlan, RetrievalResult, SourceScope
from core.plugins.plugin_step_protocol import StepContext
from core.services.intelligence.retrieval_audit import (
    build_retrieval_audit, candidate_key, apply_selected_quotes,
)


MIN_CITATION_MATCH_SCORE = 0.35
MIN_CITATION_TERM_COUNT = 2
CITATION_STOP_WORDS = {
    "about", "after", "also", "answer", "because", "before", "being",
    "could", "does", "from", "have", "into", "more", "other", "that",
    "their", "there", "these", "this", "those", "through", "using",
    "what", "when", "where", "which", "while", "with", "would",
}


class BuildRetrievalPlanStep(BaseStep):
    step_type = "BUILD_RETRIEVAL_PLAN"
    label = "Build Retrieval Plan"
    category = "Intelligence"
    description = "Create an artifact-aware retrieval plan for a query."
    input_schema = {
        "query": {"type": "string", "label": "Query", "required": True},
        "allowed_source_ids": {"type": "array", "label": "Allowed Source IDs"},
        "artifact_types": {"type": "array", "label": "Artifact Types"},
        "max_results": {"type": "integer", "label": "Max Results"},
        "use_embeddings": {"type": "boolean", "label": "Use Vector Fallback"},
    }

    def execute(self, context: StepContext, inputs: dict):
        service = context.hybrid_retrieval_service
        query = str(inputs.get("query") or "")
        allowed = _list(inputs.get("allowed_source_ids"))
        artifact_types = _list(inputs.get("artifact_types"))
        send_limit = int(inputs.get("max_results") or 10)
        max_results = max(20, min(40, send_limit * 2))
        use_embeddings = bool(inputs.get("use_embeddings", True))
        if service and hasattr(service, "build_plan"):
            plan = service.build_plan(
                query,
                allowed_source_ids=allowed,
                artifact_types=artifact_types or None,
                max_results=max_results,
                use_embeddings=use_embeddings,
            )
        else:
            plan = RetrievalPlan(
                query=query,
                allowed_source_ids=allowed,
                artifact_types=artifact_types,
                use_embeddings=use_embeddings,
                max_results=max_results,
            )
        return self.build_result(
            json.dumps(asdict(plan), ensure_ascii=False),
            state_updates={"retrieval_send_limit": send_limit},
        )


class ArtifactRetrieveStep(BaseStep):
    step_type = "ARTIFACT_RETRIEVE"
    label = "Artifact Retrieve"
    category = "Intelligence"
    description = "Retrieve structured artifacts and vector fallback results."
    input_schema = {
        "plan": {"type": "json", "label": "Retrieval Plan"},
        "query": {"type": "string", "label": "Query"},
        "allowed_source_ids": {"type": "array", "label": "Allowed Source IDs"},
        "max_results": {"type": "integer", "label": "Max Results"},
    }

    def execute(self, context: StepContext, inputs: dict):
        service = context.hybrid_retrieval_service
        if not service:
            return self.build_result("[]")
        plan = _plan(inputs.get("plan"))
        state = context.state if isinstance(context.state, dict) else {}
        if plan is None:
            query = str(inputs.get("query") or "")
            if hasattr(service, "build_plan"):
                plan = service.build_plan(
                    query,
                    allowed_source_ids=_list(inputs.get("allowed_source_ids")),
                    max_results=int(inputs.get("max_results") or 10),
                )
            else:
                plan = RetrievalPlan(
                    query=query,
                    allowed_source_ids=_list(inputs.get("allowed_source_ids")),
                    max_results=int(inputs.get("max_results") or 10),
                )
        state_updates = {}
        if not state.get("retrieval_send_limit"):
            requested = max(1, int(plan.max_results or 10))
            plan = replace(
                plan, max_results=max(20, min(40, requested * 2))
            )
            state_updates["retrieval_send_limit"] = requested
        results = service.retrieve(plan)
        return self.build_result(
            json.dumps([_result_dict(item) for item in results], ensure_ascii=False),
            state_updates=state_updates,
        )


class PackArtifactContextStep(BaseStep):
    step_type = "PACK_ARTIFACT_CONTEXT"
    label = "Pack Artifact Context"
    category = "Intelligence"
    description = "Pack retrieval results into compact citation-ready context."
    input_schema = {
        "query": {"type": "string", "label": "Query", "required": True},
        "results": {"type": "json", "label": "Retrieval Results", "required": True},
    }

    def execute(self, context: StepContext, inputs: dict):
        packer = context.context_packing_service
        if not packer:
            return self.build_result("")
        results = [_retrieval_result(item) for item in _json_list(inputs.get("results"))]
        state = context.state if isinstance(context.state, dict) else {}
        try:
            send_limit = int(state.get("retrieval_send_limit") or 10)
        except (TypeError, ValueError):
            send_limit = 10
        send_pool = results[:max(1, send_limit)]
        from core.services.intelligence import context_sources
        known = dict(state.get(context_sources.STATE_KEY) or {})
        bundle = packer.pack(str(inputs.get("query") or ""), send_pool,
                             first_label=context_sources.next_number(known))
        known.update(bundle.metadata.get("sources") or {})
        audit = build_retrieval_audit(
            str(inputs.get("query") or ""),
            results,
            {candidate_key(item) for item in bundle.items},
            previous=state.get("retrieval_context_audit"),
        )
        return self.build_result(
            bundle.text,
            state_updates={
                "artifact_context_bundle": asdict(bundle),
                "retrieval_context_audit": audit,
                context_sources.STATE_KEY: known,
            },
        )


class SourceStageStep(BaseStep):
    step_type = "SOURCE_STAGE"
    label = "Source Stage"
    category = "Intelligence"
    description = "Request source intelligence processing through the scheduler."
    input_schema = {
        "source_id": {"type": "string", "label": "Source ID", "required": True},
        "source_ids": {"type": "array", "label": "Source IDs"},
        "stage": {"type": "string", "label": "Stage"},
        "stages": {"type": "array", "label": "Stages"},
        "action": {"type": "string", "label": "Action"},
        "mode": {"type": "string", "label": "Processing mode"},
        "expected_project": {"type": "array", "label": "Project identity"},
    }

    def execute(self, context: StepContext, inputs: dict):
        service = context.source_intelligence_service
        source_id = str(inputs.get("source_id") or "")
        action = str(inputs.get("action") or "run_stage")
        stage = str(inputs.get("stage") or "")
        if not service:
            return self.build_result({"error": "Source intelligence service is unavailable."})
        if action == "process_plan":
            return self._process_plan(service, source_id, context, inputs)
        if action == "run_missing":
            jobs = service.run_missing(source_id)
        elif action == "rerun_stale":
            jobs = service.rerun_stale(source_id)
        elif action == "delete_derived":
            jobs = service.delete_derived(source_id, stage or None)
        else:
            jobs = service.run_stage(source_id, stage)
        return self.build_result(str(jobs))

    def _process_plan(self, service, source_id, context, inputs):
        try:
            result = service.process_plan(source_id, mode=inputs.get("mode") or "missing",
                stages=_list(inputs.get("stages")), expected_project=_list(inputs.get("expected_project")) or None,
                cancel_check=context.is_aborted)
            return self.build_result(result, state_updates={"source_processing_result": result})
        except (ValueError, RuntimeError) as exc:
            result = {"status": "failed", "error": str(exc), "results": []}
            return self.build_result(result, state_updates={"source_processing_result": result})


class CitationValidateStep(BaseStep):
    step_type = "CITATION_VALIDATE"
    label = "Validate Citations"
    category = "Intelligence"
    description = "Deterministically match answer sentences to retrieved evidence."
    input_schema = {
        "answer": {"type": "string", "label": "Answer", "required": True},
        "context": {"type": "string", "label": "Evidence context", "required": True},
    }

    def execute(self, context: StepContext, inputs: dict):
        answer = str(inputs.get("answer") or "")
        source_context = str(inputs.get("context") or "")
        from core.services.intelligence import context_sources
        state = context.state if isinstance(context.state, dict) else {}
        blocks = context_sources.blocks(source_context, state.get(context_sources.STATE_KEY))
        citations, unsupported, numbered_answer = self._validate(answer, blocks)
        payload = self._payload(citations, unsupported)
        audit = apply_selected_quotes(
            context.state.get("retrieval_context_audit"), citations
        )
        ui_payloads = self._ui_payloads(
            context, payload, citations, unsupported, blocks, numbered_answer
        )
        if audit.get("candidates"):
            highlight_payload = {
                "type": "rag_context_highlights",
                "audit": audit,
                "citations": citations,
                "attach_to_previous": True,
            }
            hide_index = next(
                (
                    index for index, item in enumerate(ui_payloads)
                    if item.get("type") == "hide_status"
                ),
                len(ui_payloads),
            )
            ui_payloads.insert(hide_index, highlight_payload)
        return self.build_result(
            json.dumps(payload, ensure_ascii=False),
            state_updates={
                "citation_validation": payload,
                "retrieval_context_audit": audit,
            },
            ui_payloads=ui_payloads,
        )

    @staticmethod
    def _payload(citations: list[dict], unsupported: list[str]) -> dict:
        return {
            "citations": citations,
            "unsupported_sentences": unsupported,
            "warning": (
                f"{len(unsupported)} answer sentence(s) were not matched to evidence."
                if unsupported else ""
            ),
        }

    @staticmethod
    def _ui_payloads(context, payload, citations, unsupported, blocks, answer):
        from core.engine.ui_payloads import build_ui_payloads
        items = build_ui_payloads(
            "chat_widgets", json.dumps(payload, ensure_ascii=False),
            step=getattr(context, "_step_proxy", None), trace_id=context.trace_id,
        )
        if citations:
            items.insert(0, {"type": "replace_stream_text", "text": answer})
        if blocks and unsupported:
            count = len(unsupported)
            items.insert(-1, {
                "type": "citation_coverage_warning", "count": count,
                "text": (
                    f"Source check: {count} answer sentence(s) could not be "
                    "matched confidently to the retrieved passages."
                ),
            })
        return items

    @classmethod
    def _validate(cls, answer: str, blocks: list[dict]):
        parts = re.split(r"(?<=[.!?])(\s+)", answer)
        citations, unsupported = [], []
        for index in range(0, len(parts), 2):
            sentence = parts[index].strip()
            if len(sentence) < 20:
                continue
            cited = set(re.findall(r"\bS\d+\b", sentence))        # the passage the model names, if it fits
            score, match = cls._best_match(sentence, [block for block in blocks if block.get("label") in cited])
            if not match or score < MIN_CITATION_MATCH_SCORE:
                score, match = cls._best_match(sentence, blocks)
            if not match or score < MIN_CITATION_MATCH_SCORE:
                unsupported.append(sentence)
                continue
            number = len(citations) + 1
            citations.append(cls._citation(match, sentence, score, number))
            parts[index] = parts[index].rstrip() + f" [{number}]"
        return citations, unsupported, "".join(parts)

    @staticmethod
    def _best_match(sentence: str, blocks: list[dict]):
        from core.services.intelligence.retrieval_ranking import folded_text, query_terms
        terms = {
            term for term in query_terms(sentence)
            if len(term) >= 4 and term not in CITATION_STOP_WORDS
        }
        if len(terms) < MIN_CITATION_TERM_COUNT:
            return 0.0, None
        scored = []
        for block in blocks:
            haystack = folded_text(block.get("text", ""))
            overlap = sum(term in haystack for term in terms)
            scored.append((overlap / max(1, len(terms)), block))
        return max(scored, key=lambda item: item[0], default=(0.0, None))

    @staticmethod
    def _citation(match: dict, sentence: str, score: float, number: int) -> dict:
        return {
            "citation_number": number,
            "source": match.get("label", ""),
            "artifact_id": match.get("artifact_id", ""),
            "doc_name": match.get("doc_name", ""),
            "source_id": match.get("source_id", ""),
            "source_locator": match.get("locator", {}),
            "quote": match.get("text", "")[:500],
            "note": sentence,
            "validation_score": round(score, 3),
            "validation": "deterministic",
        }


def _list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return _list(parsed)
        except Exception:
            pass
        return [part.strip() for part in value.split(",") if part.strip()]
    return [str(value)]


def _json_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []
    return []


def _json_value(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return value
    return value


def _clean_placeholder(value: Any) -> str:
    text = str(value or "").strip()
    return "" if text.startswith("{") and text.endswith("}") else text


def _plan(value: Any) -> RetrievalPlan | None:
    if isinstance(value, RetrievalPlan):
        return value
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            return None
    if isinstance(value, dict):
        fields = RetrievalPlan.__dataclass_fields__
        payload = {key: value.get(key) for key in fields if key in value}
        if isinstance(payload.get("source_scope"), dict):
            payload["source_scope"] = SourceScope(**payload["source_scope"])
        return RetrievalPlan(**payload)
    return None


def _retrieval_result(value: Any) -> RetrievalResult:
    if isinstance(value, RetrievalResult):
        return value
    if isinstance(value, dict):
        fields = RetrievalResult.__dataclass_fields__
        return RetrievalResult(**{key: value.get(key) for key in fields if key in value})
    return RetrievalResult(artifact_id="", artifact_type="", exact_text=str(value or ""))


def _result_dict(value: Any) -> dict:
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, dict):
        return value
    return {"text": str(value)}
