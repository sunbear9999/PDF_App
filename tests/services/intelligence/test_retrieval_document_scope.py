"""Research-assistant filters: document tags select documents; duplicate file names stay searchable."""
from types import SimpleNamespace

from core.engine.steps.rag_search_step import _scope_message
from core.models.intelligence_models import SourceScope
from core.services.intelligence.hybrid_retrieval_service import HybridRetrievalService
from core.services.intelligence.retrieval_scope import apply_document_tags

SOURCES = [{"id": "s1", "path": "/laws/a/Act.pdf", "title": "Act.pdf"},
           {"id": "s2", "path": "/laws/b/Act.pdf", "title": "Act.pdf"},
           {"id": "s3", "path": "/cases/Case.pdf", "title": "Case.pdf"}]
TAGS = {"/laws/a/Act.pdf": [{"name": "laws"}], "/cases/Case.pdf": [{"name": "supreme court"}, {"name": "laws"}]}


def _pm():
    return SimpleNamespace(list_sources=lambda: SOURCES, get_doc_tag_map=lambda: TAGS,
                           get_all_tags=lambda: [{"name": "laws"}, {"name": "supreme court"}])


def test_document_tags_become_the_documents_that_carry_them():
    rest, scope = apply_document_tags(_pm(), SourceScope(), ["supreme court"], "AND")
    assert rest == [] and scope.source_ids == ["s3"]
    _, scope = apply_document_tags(_pm(), SourceScope(), ["laws", "supreme court"], "OR")
    assert scope.source_ids == ["s1", "s3"]
    _, scope = apply_document_tags(_pm(), SourceScope(source_ids=["s1", "s2"]), ["laws"], "AND")
    assert scope.source_ids == ["s1"]                       # intersected with the chosen documents


def test_no_tagged_document_blocks_the_search_and_says_why():
    _, scope = apply_document_tags(_pm(), SourceScope(source_ids=["s2"]), ["supreme court"], "AND")
    assert scope.unresolved_refs and "supreme court" in scope.unresolved_refs[0]
    assert "Filter Context" in _scope_message(scope.unresolved_refs)


def test_passage_tags_that_are_not_document_tags_stay_filters():
    rest, scope = apply_document_tags(_pm(), SourceScope(), ["reviewed", "laws"], "AND")
    assert rest == ["reviewed"] and scope.source_ids == ["s1", "s3"]


def test_paths_resolve_uniquely_where_a_shared_file_name_does_not():
    service = HybridRetrievalService(project_manager=_pm())
    assert service.resolve_source_scope(source_refs=["Act.pdf"]).unresolved_refs == ["Act.pdf"]
    scope = service.resolve_source_scope(source_refs=["/laws/a/Act.pdf", "/laws/b/Act.pdf", "/cases/Case.pdf"])
    assert scope.source_ids == ["s1", "s2", "s3"] and not scope.unresolved_refs
    plan = service.build_plan("precedent", allowed_docs=["/laws/a/Act.pdf", "/cases/Case.pdf"],
                              tag_filters=["supreme court"], tag_logic="AND")
    assert plan.allowed_source_ids == ["s3"] and plan.tag_filters == []


def test_rag_context_fits_the_final_request_budget():
    from core.engine.steps.rag_search_step import RagSearchStep
    from core.utils.context_budget import fit_text_request
    roles = SimpleNamespace(resolve_role=lambda role: "gemma4:e2b", max_context_tokens_for_model=lambda m, role="": 8192)
    budget = RagSearchStep()._context_budget_chars(SimpleNamespace(model_role_service=roles))
    system, question = "S" * 3000, "\n\nUser: what are some important precedents"
    query = "--- DOCUMENT CONTEXT ---\n" + "x" * budget + question
    assert not fit_text_request(query, system, context_limit=8192, output_limit=1024)[1]
