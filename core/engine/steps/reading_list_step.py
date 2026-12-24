"""Blueprint step: build a Reading list (matches, reading ranges, sources to find).

Runs the same deterministic ``ReadingListService`` as the Intelligence dock's
Reading list tab, so a blueprint can feed its ranges or recommended works to
later steps. The output is the result as JSON.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List

from core.engine.steps.base_step import BaseStep
from core.plugins.plugin_step_protocol import StepContext


def _terms(value: Any, general: bool) -> List[Dict[str, Any]]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = [part.strip() for part in value.replace("\n", ",").split(",")]
    scope = "general" if general else "entities"
    terms = []
    for item in value or []:
        if isinstance(item, dict) and item.get("text"):
            terms.append({"text": str(item["text"]), "scope": item.get("scope") or scope,
                          "threshold": item.get("threshold")})
        elif str(item or "").strip():
            terms.append({"text": str(item).strip(), "scope": scope, "threshold": None})
    return terms


class ReadingListStep(BaseStep):
    step_type = "READING_LIST"
    label = "Reading List"
    category = "Intelligence"
    description = ("Find the shortest page ranges covering the most concepts, the matches per concept, "
                   "and cited works worth finding. Deterministic; uses meaning matches when the embedding model is set up.")
    input_schema = {
        "terms": {"type": "array", "label": "Concepts (text, or {text, scope, threshold})", "required": True},
        "general": {"type": "boolean", "label": "Match any passage (not only entities)"},
        "threshold": {"type": "number", "label": "Similarity (0.30–1.00)"},
        "max_span": {"type": "integer", "label": "Max span (pages)"},
        "min_unique_terms": {"type": "integer", "label": "Min concepts per range"},
        "allowed_source_ids": {"type": "array", "label": "Source IDs (all when empty)"},
    }
    output_schema = {"result": {"type": "json", "label": "Reading list"}}

    def execute(self, context: StepContext, inputs: dict):
        from core.services.intelligence import similarity_defaults as defaults
        from core.services.intelligence.entity_index_service import EntityIndexService
        from core.services.intelligence.reading_list import ReadingListService
        pm = context.project_manager
        index = EntityIndexService(pm, context.llm_manager, context.model_role_service)
        service = ReadingListService(pm, context.artifact_service, index, context.llm_manager)
        allowed = inputs.get("allowed_source_ids") or []
        request = {"terms": _terms(inputs.get("terms"), bool(inputs.get("general"))),
                   "threshold": float(inputs.get("threshold") or defaults.PASSAGE),
                   "max_span": int(inputs.get("max_span") or 5),
                   "min_unique_terms": int(inputs.get("min_unique_terms") or 1),
                   "source_ids": [str(s) for s in (allowed if isinstance(allowed, list) else [allowed]) if s]}
        result = service.build(request, cancel_check=context.is_aborted)
        return self.build_result(json.dumps(result, ensure_ascii=False, default=str))
