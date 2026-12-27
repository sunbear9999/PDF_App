import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.engine.action_model import ActionStep
from core.engine.steps.llm_query_step import LLMQueryStep
from core.engine.steps.rag_search_step import RagSearchStep
from core.engine.steps.intelligence_steps import CitationValidateStep
from core.plugins.plugin_step_protocol import StepContext
from core.services.intelligence.retrieval_audit import (
    apply_selected_quotes,
    audit_for_prompt,
    build_retrieval_audit,
    candidate_key,
)
from core.models.intelligence_models import RetrievalResult
from core.services.intelligence.context_packing_service import ContextPackingService
from gui.docks.unified_research.components.chat_streamer import ChatMessageWidget
from gui.docks.unified_research.components.rag_context_viewer import (
    RagContextViewerDialog,
    _highlight_html,
)
from core.registries.ai_widget_definitions import _parse_live_stream


APP = QApplication.instance() or QApplication([])


def _candidate(index):
    return {
        "artifact_id": f"a{index}",
        "artifact_type": "block",
        "source_id": "source-1",
        "doc_name": "paper.pdf",
        "source_locator": {"page": index},
        "text": f"Raw evidence chunk {index} contains exact source language.",
        "score": 1.0 - index / 100,
        "reason": "hybrid rank",
    }


def test_audit_distinguishes_sent_context_and_highlights_selected_quotes():
    candidates = [_candidate(index) for index in range(20)]
    sent = {candidate_key(item) for item in candidates[:10]}
    audit = build_retrieval_audit("question", candidates, sent)
    prompt = "\n".join(item["text"] for item in candidates[:10])

    scoped = audit_for_prompt(audit, prompt)
    highlighted = apply_selected_quotes(scoped, [{
        "artifact_id": "a3",
        "quote": "exact source language",
    }])

    assert highlighted["candidate_count"] == 20
    assert highlighted["sent_count"] == 10
    assert all(
        item["received_by_model"]
        for item in highlighted["candidates"]
        if item["artifact_id"] in {f"a{i}" for i in range(10)}
    )
    selected = next(
        item for item in highlighted["candidates"]
        if item["artifact_id"] == "a3"
    )
    assert selected["selected_quotes"] == ["exact source language"]


def test_shared_rag_step_fetches_twenty_candidates_but_sends_requested_ten():
    class _Manager:
        ai_enabled = True
        collection = object()

        def has_rag_sources(self):
            return True

        def get_embedding(self, _query):
            return [0.1]

        def query_by_raw_embedding(self, _embedding, **kwargs):
            assert kwargs["n_results"] == 20
            return {
                "ids": [[f"id-{i}" for i in range(20)]],
                "documents": [[f"raw candidate text {i}" for i in range(20)]],
                "metadatas": [[{
                    "doc_name": "paper.pdf",
                    "source_id": "source-1",
                    "page": i,
                } for i in range(20)]],
                "distances": [[i / 100 for i in range(20)]],
            }

    result = RagSearchStep().execute(
        StepContext(llm_manager=_Manager(), state={}),
        {"queries": ["question"], "n_results": 10},
    )

    audit = result.state_updates["retrieval_context_audit"]
    assert audit["candidate_count"] == 20
    assert audit["sent_count"] == 10
    assert "raw candidate text 9" in result.raw_value
    assert "raw candidate text 10" not in result.raw_value


def test_planned_multi_query_rag_keeps_unique_short_source_aliases():
    class _Hybrid:
        def build_plan(self, query, **_kwargs):
            return SimpleNamespace(query=query, source_scope=SimpleNamespace(unresolved_refs=[]))

        def retrieve(self, plan):
            slug = plan.query.split()[0].casefold()
            return [RetrievalResult(
                artifact_id=f"artifact:{slug}", artifact_type="sentence",
                source_id="source-1", source_title="paper.pdf",
                exact_text=f"Evidence for {plan.query}.", score=1.0,
            )]

    state = {}
    context = StepContext(
        state=state, hybrid_retrieval_service=_Hybrid(),
        context_packing_service=ContextPackingService(),
    )
    first = RagSearchStep().execute(
        context, {"queries": ["initial topic"], "n_results": 1}
    )
    state.update(first.state_updates)
    second = RagSearchStep().execute(context, {
        "queries": [{"query": "targeted gap", "reason": "coverage"}],
        "n_results": 1,
    })

    assert first.raw_value.startswith("[S1]")
    assert second.raw_value.startswith("[S2]")
    assert set(second.state_updates["context_sources"]) == {"S1", "S2"}


def test_every_visible_llm_step_inherits_standard_retrieval_audit_payload():
    class _LLM:
        def query(self, **_kwargs):
            return "Evidence-based answer."

    candidates = [_candidate(index) for index in range(20)]
    audit = build_retrieval_audit(
        "question",
        candidates,
        {candidate_key(item) for item in candidates[:10]},
    )
    prompt = "\n".join(item["text"] for item in candidates[:10])
    step = ActionStep(
        step_id="plugin_answer",
        step_type="LLM_QUERY",
        ui_format="live_stream",
        ui_target="plugin_tool",
    )
    context = StepContext(
        llm_manager=_LLM(),
        state={"selected_model": "test-model", "retrieval_context_audit": audit},
    )
    context._step_proxy = step

    result = LLMQueryStep().execute(
        context,
        {"query": prompt, "_resolved_model": "test-model"},
    )

    payload = next(
        item for item in result.ui_payloads
        if item.get("type") == "rag_context_view"
    )
    assert payload["audit"]["sent_count"] == 10
    assert payload["audit"]["candidate_count"] == 20
    assert result.ui_payloads[-1] == {
        "type": "hide_status", "keep_active": True
    }


def test_rag_view_button_opens_nonempty_ranked_context_dialog():
    candidates = [_candidate(index) for index in range(2)]
    candidates[0]["selected_quotes"] = ["exact source language"]
    audit = build_retrieval_audit(
        "question", candidates, {candidate_key(candidates[0])}
    )
    audit["candidates"][0]["selected_quotes"] = ["exact source language"]
    widget = ChatMessageWidget(
        "AI Agent",
        theme={
            "bg_main": "#202124", "bg_panel": "#292a2d",
            "bg_input": "#1f2023", "text_main": "#fff",
            "text_muted": "#aaa", "border": "#444", "accent": "#b366ff",
        },
        app_context=SimpleNamespace(viewer=None),
    )
    widget.set_rag_context(audit)

    assert not widget.rag_context_button.isHidden()
    assert "1/2 sent" in widget.rag_context_button.text()
    widget._show_rag_context()
    APP.processEvents()

    assert isinstance(widget._rag_context_dialog, RagContextViewerDialog)
    assert widget._rag_context_dialog.cards.count() == 3  # two cards + stretch
    assert "<mark" in _highlight_html(
        candidates[0]["text"], ["exact source language"]
    )
    widget._rag_context_dialog.close()
    widget.deleteLater()
    APP.processEvents()


def test_citation_validation_numbers_answer_and_matching_cards():
    source_context = (
        "[S1] paper.pdf · p. 3 · Findings\n"
        "The Tihō governed the community's obligations and public duties."
    )
    context = StepContext(state={
        "context_sources": {
            "S1": {
                "artifact_id": "sentence:tiho", "source_id": "source-1",
                "doc_name": "paper.pdf", "source_locator": {"page": 2},
            }
        }
    })
    answer = "The Tihō governed community obligations and public duties."

    result = CitationValidateStep().execute(
        context, {"answer": answer, "context": source_context}
    )
    replace = next(item for item in result.ui_payloads
                   if item.get("type") == "replace_stream_text")
    cards = next(item for item in result.ui_payloads
                 if item.get("type") == "citation_cards")
    citation = cards["items"][0]

    assert replace["text"].endswith("[1]")
    assert citation["citation_number"] == 1
    assert citation["source"] == "S1"
    assert citation["artifact_id"] == "sentence:tiho"


def test_the_passage_the_model_names_is_the_one_linked():
    context = ("[S1] Law · p. 1\nTreaty hunting rights survived statehood under the Mille Lacs test.\n\n"
               "[S2] Law · p. 2\nTreaty hunting rights survived statehood under the Mille Lacs test, wrote the Court in Herrera.\n\n"
               "[S3] Law · p. 3\nRoads and bridges.")

    def linked(answer):
        result = CitationValidateStep().execute(StepContext(state={}), {"answer": answer, "context": context})
        cards = next(item for item in result.ui_payloads if item.get("type") == "citation_cards")
        return cards["items"][0]["source"]
    said = "Treaty hunting rights survived statehood under the Mille Lacs test, wrote the Court in Herrera"
    assert linked(f"{said}.") == "S2" and linked(f"{said} [S1].") == "S1"
    assert linked(f"{said} [S3].") == "S2"          # a passage about something else is not evidence


def test_think_only_completion_gets_visible_failure_instead_of_blank_answer():
    payloads = _parse_live_stream("<think>I found no matching context.</think>")

    assert payloads[0]["type"] == "replace_stream_text"
    assert "did not return a final answer" in payloads[0]["text"]


def test_citation_bubble_displays_the_answer_marker_number():
    widget = ChatMessageWidget(
        "AI Agent", theme={}, app_context=SimpleNamespace(viewer=None)
    )
    widget.set_citations([{
        "doc_name": "paper.pdf", "quote": "Exact evidence.",
        "note": "Supported claim.",
        "source_meta": {"citation_number": 1},
    }])
    bubble = widget._small_citations[0][1]

    assert "[1]" in bubble.lbl_doc.text()
    widget.deleteLater()
    APP.processEvents()
