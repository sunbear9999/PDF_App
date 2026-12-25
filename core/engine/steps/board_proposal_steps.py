"""Suggested board changes and manifest updates: the deterministic work around one model call each.

``BOARD_CHANGES_REQUEST`` writes a request that fits the model: the answer, the cards the user selected in
full, short titles of related cards, the passages the answer used and the card types. ``BOARD_CHANGES_CHECK``
reads the model's lines, checks them and shows them for review. ``MANIFEST_REQUEST`` does the same for the
project manifest. No step here changes the board, the sources or the manifest.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from core.engine.steps.base_step import BaseStep
from core.plugins.plugin_step_protocol import StepContext
from core.services.intelligence import context_sources
from core.services.knowledge import board_card_text, board_prompts, board_proposals, board_type_guide
from core.services.knowledge import project_manifest
from core.utils.context_budget import SHORTENED_MARKER, estimate_tokens

ANSWER_CONTEXT = 16384
BOARD_TOKENS, MANIFEST_TOKENS = 1500, 500
OVERHEAD_TOKENS = 300
PASSAGE_STATE_KEYS = ("rag_context", "context", "project_context")
MAX_PASSAGES, PASSAGE_CHARS = 6, 700
BOARD_STATE_KEY = "board_changes_context"


def model_context(context: StepContext) -> int:
    """The context size the next LLM step will get for the main answer model."""
    limit, roles = 8192, context.model_role_service
    if roles:
        try:
            model = roles.resolve_role("main_answer_model") or context.state.get("selected_model", "")
            limit = int(roles.max_context_tokens_for_model(model, role="main_answer_model"))
        except Exception:
            pass
    return min(limit, ANSWER_CONTEXT)


def _prompt(context: StepContext, key: str) -> str:
    text = context.prompt_manager.get_prompt(key) if context.prompt_manager else ""
    if not text:
        raise KeyError(f"Required Prompt Manager key is unavailable: {key}")
    return text


def shorten(text: str, tokens: int) -> str:
    """Keep the start and the end of a long text: an answer opens with its point and closes with next steps."""
    if estimate_tokens(text) <= tokens:
        return text
    room = max(200, int(len(text) * tokens / estimate_tokens(text)) - len(SHORTENED_MARKER))
    return text[:room * 2 // 3].rsplit(" ", 1)[0] + SHORTENED_MARKER + text[-(room // 3):].split(" ", 1)[-1]


def passages_in(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    found, seen = [], set()
    for key in PASSAGE_STATE_KEYS:
        for block in context_sources.blocks(str(state.get(key) or ""), state.get(context_sources.STATE_KEY)):
            if block["label"] not in seen and block.get("source_id"):
                seen.add(block["label"])
                found.append(block)
    return found


def best_part(text: str, about: set, limit: int = PASSAGE_CHARS) -> str:
    """The stretch of whole sentences that shares most words with the answer."""
    from core.services.extraction.sentence_boundaries import split_sentences
    text = board_card_text.clean(text)
    if len(text) <= limit:
        return text
    sentences = split_sentences(text) or [text]
    best, score = text[:limit], -1
    for start in range(len(sentences)):
        part = ""
        for sentence in sentences[start:]:
            if part and len(part) + len(sentence) + 1 > limit:
                break
            part = f"{part} {sentence}".strip()
        overlap = len(board_card_text.words(part) & about)
        if overlap > score:
            best, score = part[:limit], overlap
    return best


def passage_text(passages: List[Dict[str, Any]], answer: str, tokens: int) -> str:
    about, cited = board_card_text.words(answer), set(re.findall(r"\bS\d+\b", answer))
    ranked = sorted(passages, key=lambda p: (p["label"] not in cited, -len(board_card_text.words(p["text"]) & about)))
    lines, used = [], 0
    for block in ranked[:MAX_PASSAGES]:
        source = ", ".join(filter(None, [block.get("doc_name"), context_sources.page_text(block.get("source_locator") or {})]))
        line = f"[{block['label']}] ({source}) {best_part(block['text'], about)}"
        used += estimate_tokens(line)
        if used > tokens:
            break
        lines.append(line)
    return "\n".join(lines)


class BoardChangesRequestStep(BaseStep):
    step_type = "BOARD_CHANGES_REQUEST"
    label = "Prepare Board Changes"
    category = "Workspace"
    description = "Pack the answer, selected cards, passages and card types into one request that fits the model."
    input_schema = {"question": {"type": "string", "label": "What the user asked"},
                    "answer_state_key": {"type": "string", "label": "State key of the answer"}}
    output_schema = {"board_changes_request": {"type": "string", "label": "The finished request"}}

    def execute(self, context: StepContext, inputs: dict):
        state, registry = context.state, context.ontology_registry
        answer = board_card_text.clean_lines(str(state.get(str(inputs.get("answer_state_key") or "final_answer")) or ""))
        question = board_card_text.cut(board_card_text.clean(inputs.get("question")), 600)
        workspace_id = int(state.get("_open_workspace_id") or 1)
        model = context.project_manager.get_workspace_data(workspace_id) if context.project_manager else None
        guide = board_type_guide.guide(registry)
        limit = model_context(context)
        room = (limit - min(BOARD_TOKENS, limit // 3) - OVERHEAD_TOKENS - estimate_tokens(guide) - estimate_tokens(question)
                - sum(estimate_tokens(_prompt(context, key)) for key in
                      ("Board Changes System", "Board Changes Edit Rule", "Board Changes Query")))
        room = max(500, room)
        selected = state.get("_selected_workspace_node_ids") if state.get("include_selected_nodes") else []
        cards = board_card_text.render(model, selected, registry, room * 3 // 10)
        others, other_ids = board_card_text.other_cards(
            model, list(cards.id_map.values()), f"{question} {answer}", room // 10)
        shown_answer = shorten(answer, room * 7 // 20)
        left = room - sum(estimate_tokens(part) for part in (cards.text, others, shown_answer))
        passages = passage_text(passages_in(state), answer, max(0, left - 40))
        rule = _prompt(context, "Board Changes Edit Rule") if cards.text or others else ""
        request = board_prompts.fill(_prompt(context, "Board Changes Query"), {
            "reminder": self._reminder(context, cards),
            "type_guide": guide, "question": question or "(not given)", "answer": shown_answer,
            "cards": f"\nYOUR CARDS (the user selected these):\n{cards.text}\n" if cards.text else "",
            "others": f"\nOTHER CARDS ON THE BOARD (titles only, for links):\n{others}\n" if others else "",
            "passages": f"\nPASSAGES (for quotes):\n{passages}\n" if passages else "\nPASSAGES: none, so write no quote cards.\n"})
        kept = {"id_map": {**cards.id_map, **other_ids}, "editable": list(cards.id_map),
                "text_locked": sorted(cards.shortened), "workspace_id": workspace_id}
        return self.build_result(request, state_updates={BOARD_STATE_KEY: kept, "board_changes_rule": rule})

    @staticmethod
    def _reminder(context: StepContext, cards) -> str:
        ids = [short for short in cards.id_map if short not in cards.shortened][:6]
        return board_prompts.fill(_prompt(context, "Board Changes Reminder"), {"ids": ", ".join(ids)}).join((" ", "")) if ids else ""


class BoardChangesCheckStep(BaseStep):
    step_type = "BOARD_CHANGES_CHECK"
    label = "Check Board Changes"
    category = "Workspace"
    description = "Check suggested cards, edits, quotes and links, then show them for review. Changes nothing by itself."
    input_schema = {"written_state_key": {"type": "string", "label": "State key of the model's lines"}}
    output_schema = {"board_changes": {"type": "json", "label": "Checked suggestions"}}

    def execute(self, context: StepContext, inputs: dict):
        state = context.state
        kept = state.get(BOARD_STATE_KEY) or {}
        workspace_id = int(kept.get("workspace_id") or 1)
        model = context.project_manager.get_workspace_data(workspace_id) if context.project_manager else None
        reader = board_proposals.Reader(
            context.ontology_registry, id_map=kept.get("id_map") or {}, editable=kept.get("editable") or [],
            text_locked=kept.get("text_locked") or [], passages=passages_in(state), model=model, workspace_id=workspace_id)
        proposal = reader.read(str(state.get(str(inputs.get("written_state_key") or "board_changes_written")) or ""))
        proposal["trace_id"] = context.trace_id
        payload = {"type": "board_changes", "attach_to_previous": True, "proposal": proposal}
        summary = {key: len(proposal[key]) for key in ("cards", "edits", "links")}
        return self.build_result(json.dumps(summary), state_updates={"board_changes": proposal},
                                 ui_payloads=[payload, {"type": "hide_status"}])


class ManifestRequestStep(BaseStep):
    step_type = "MANIFEST_REQUEST"
    label = "Prepare Manifest Update"
    category = "Project"
    description = "Pack the project notes, the project's sources and the last exchange into one short request."
    input_schema = {"question": {"type": "string", "label": "What the user asked"},
                    "answer": {"type": "string", "label": "The finished answer"}}
    output_schema = {"manifest_request": {"type": "string", "label": "The finished request"}}

    def execute(self, context: StepContext, inputs: dict):
        limit = model_context(context)
        room = max(600, limit - min(MANIFEST_TOKENS, limit // 3) - OVERHEAD_TOKENS - sum(
            estimate_tokens(_prompt(context, key)) for key in ("Manifest Changes System", "Manifest Changes Query")))
        notes = project_manifest.render(self._stored(context)) or "(empty: start with a Core Thesis or Goals)"
        question = board_card_text.cut(board_card_text.clean(inputs.get("question")), 800)
        notes = shorten(notes, room // 3)
        overview = shorten(self._overview(context.project_manager), room // 5)
        left = room - sum(map(estimate_tokens, (notes, question, overview)))
        answer = shorten(board_card_text.clean_lines(str(inputs.get("answer") or "")), min(2600, max(300, left)))
        return self.build_result(board_prompts.fill(_prompt(context, "Manifest Changes Query"), {
            "notes": notes, "overview": overview, "question": question, "answer": answer}))

    @staticmethod
    def _stored(context: StepContext) -> Any:
        pm = context.project_manager
        return pm.get_metadata("project_manifest", "{}") if pm else context.state.get("project_manifest")

    @staticmethod
    def _overview(pm) -> str:
        if pm is None:
            return ""
        from core.services.intelligence.research_focus_service import ResearchFocusService
        from core.services.knowledge.workspace_send import source_titles
        try:
            focuses = [str(focus.get("label") or "") for focus in ResearchFocusService(pm).list_focuses()]
        except Exception:
            focuses = []
        try:
            cards = [entity.properties.get("text") or entity.properties.get("title") or ""
                     for board in pm.get_workspaces() for entity in pm.get_entities_for_view(board["id"])
                     if entity.entity_type in {"entity.claim", "entity.question"}]
        except Exception:
            cards = []
        return project_manifest.overview(source_titles(pm).values(), focuses, board=cards)


STEPS = (BoardChangesRequestStep, BoardChangesCheckStep, ManifestRequestStep)
__all__ = ["STEPS", *(step.__name__ for step in STEPS)]
