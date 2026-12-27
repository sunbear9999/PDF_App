"""What each blueprint step needs before it can run.

Every built-in step type is listed, so a new one cannot be added without deciding. Plugin steps
declare ``WorkflowNodeType.requires``; without it they count as needing nothing.
"""
from __future__ import annotations

from typing import Dict, Iterable, Set, Tuple

CHAT, VISION = "chat_model", "vision_model"

STEP_REQUIREMENTS: Dict[str, Tuple[str, ...]] = {
    "LLM_QUERY": (CHAT,), "LLM_SCHEMA_QUERY": (CHAT,), "LIBRA_BIAS_EVALUATION": (CHAT,),
    # Retrieval falls back to exact words without an embedding model, so it needs nothing.
    **dict.fromkeys((
        "RAG_SEARCH", "ARTIFACT_RETRIEVE", "BUILD_RETRIEVAL_PLAN", "PACK_ARTIFACT_CONTEXT", "METHODOLOGY_RETRIEVE",
        "METHODOLOGY_PREPARE", "METHODOLOGY_CONTEXT", "METHODOLOGY_CITATIONS", "READING_LIST", "RELATE",
        "SELECT_PDF_REGION", "EXTRACT_DOCUMENT_BLOCKS", "EXTRACT_ENTITIES", "EXTRACT_DATES", "EXTRACT_CITATIONS",
        "EXTRACT_TABLES", "EXTRACT_PDF_GRID", "DETECT_PATTERNS", "RANK_BLOCKS", "BUILD_DETERMINISTIC_QUOTES",
        "ADD_TODO", "BOARD_CHANGES_REQUEST", "BOARD_CHANGES_CHECK", "MANIFEST_REQUEST", "SOURCE_STAGE",
        "CITATION_VALIDATE", "GRAPH_ENRICH_VALIDATE", "DETERMINISTIC_GRAPH_ANALYSIS", "ANALYSIS_OUTPUT_WRITE",
        "ARTIFACT_WRITE", "SOURCE_STATISTICS", "ONTOLOGY_CATALOG", "FOREACH", "BRANCH", "PYTHON_SCRIPT",
        "USER_INPUT", "DATABASE_WRITE", "LIBRARY_REF", "GRAPH_VALIDATOR", "ANALYSIS_CONTRACT", "DOCUMENT_CHUNK",
        "SECTION_EXTRACT", "SECTION_SUBGRAPH_MERGE", "SECTION_SYNTHESIS_STORE", "ANALYSIS_COMPACT",
        "ANALYSIS_FINALIZE", "EVIDENCE_STORE", "SECTION_GROUP", "QUOTE_HYDRATION", "ANALYSIS_SEND_TO_WORKSPACE",
        "ONTOLOGY_UPSERT", "AWAIT_EVENT", "DISPATCH_EVENT", "GATHER_REGISTRY_CONTEXT", "SHOW_ITEM_SELECTOR",
        "WORKSPACE_WRITE", "READ_DOCUMENT_TEXT", "QUERY_DATABASE", "NOTES_READ"), ()),
}


def blueprint_requirements(blueprint, node_types=None, library=None) -> Tuple[str, ...]:
    """Everything the steps of ``blueprint`` need, nested branches and library steps included."""
    if blueprint is None or not getattr(blueprint, "requires_model_setup", True):
        return ()
    needed: Set[str] = set()
    _collect(getattr(blueprint, "steps", None) or (), node_types, library, needed, depth=0)
    if VISION in needed:
        needed.discard(CHAT)                    # a model that reads images also answers
    return tuple(sorted(needed))


def _collect(steps: Iterable, node_types, library, needed: Set[str], depth: int) -> None:
    for step in steps:
        kind = getattr(step, "step_type", "")
        if kind == "LIBRARY_REF" and library is not None and depth < 5:
            referenced = library(getattr(step, "step_ref", "") or "")
            _collect([referenced] if referenced is not None else [], node_types, library, needed, depth + 1)
        found = STEP_REQUIREMENTS.get(kind)
        if found is None and node_types is not None:
            found = getattr(node_types.get_by_step_type(kind), "requires", ()) or ()
        wants_image = "vision" in (getattr(step, "required_model_capabilities", None) or ()) \
            or getattr(step, "model_role", None) == "vision_model"
        needed.update((VISION,) if found == (CHAT,) and wants_image else found or ())
        for branch in ("if_true", "if_false"):
            _collect(getattr(step, branch, None) or (), node_types, library, needed, depth + 1)
