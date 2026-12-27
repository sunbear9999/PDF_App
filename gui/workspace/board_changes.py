"""Suggested board changes: open the review window and put the approved items on the board.

The assistant's suggestions arrive checked (``core/services/knowledge/board_proposals.py``). Nothing changes
until the user approves items in ``BoardChangesDialog``. Approved quotes are highlighted in their source first,
off the Qt thread (``BoardQuoteSaver``); then all edits, cards and links are applied as ONE undo step.
Undo takes the cards away again but leaves the highlights, which belong to the source and are managed in Notes.
"""
from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QObject, QPointF, QRectF
from PySide6.QtWidgets import QDockWidget

from core.models.ontology_model import EntityType as E
from core.ontology.registry import OntologyRegistry
from core.services.knowledge import board_type_guide
from core.services.knowledge.board_card_text import card_parts
from core.services.knowledge.board_proposals import MIRRORED, is_empty
from core.utils.workspace_utils import compute_node_dimensions, edge_model_from_edge, node_model_from_node
from gui.utils.window_fit import fit_to_screen

GAP, PER_ROW, CARD_W, MAX_CARD_H, READABLE_PT = 60, 4, 260, 340, 11
ORIGIN = "assistant_suggestion"


def _notify(text: str, level: str = "info") -> None:
    from core.services.notifications import notify
    notify(text, level, key="workspace.board_changes", cooldown=0)


def open_review(app_context, proposal) -> bool:
    """Review from the chat: use one open workspace (this board, holding the cards it is about), or open one."""
    about = {edit["node_id"] for edit in (proposal or {}).get("edits", [])} | {
        link[end] for link in (proposal or {}).get("links", []) for end in ("source", "target")}
    view = open_view(app_context, (proposal or {}).get("workspace_id") or 1, about)
    return view is not None and review(view, proposal)


def open_view(app_context, board, about=frozenset()):
    """An open workspace brought forward, best one showing ``board`` and the cards ``about``, or a new one."""
    manager = getattr(app_context, "dock_manager", None)
    if manager is None:
        return None
    views = manager.get_inner_widgets("workspaces")
    view = max(views, default=None, key=lambda item: (
        item.current_workspace_id == board, len(about & set(item.nodes)), item.isVisible()))
    if view is None:
        view = manager.spawn("workspaces").widget()
        view._sync_workspace()                      # a new workspace loads its board on the next event loop turn
    elif isinstance(view.parentWidget(), QDockWidget):
        view.parentWidget().show()
        view.parentWidget().raise_()
    return view


def review(view, proposal) -> bool:
    """Open the review window for a proposal, on the board it was written for."""
    if not proposal or is_empty(proposal):
        _notify("There are no suggested board changes to review.")
        return False
    return BoardChanges.for_view(view).open(proposal)


def now_on_card(node) -> dict:
    """The card's current values under the keys an edit uses (``text``, ``note`` and field keys)."""
    text, note = card_parts(node_model_from_node(node, 0))
    return {**(node.entity_properties or {}), "text": text, "note": note}


class BoardChanges(QObject):
    """One per view; created on first use."""

    def __init__(self, view):
        super().__init__(view if isinstance(view, QObject) else None)
        self.view, self.dialog, self._runner, self._waiting = view, None, None, None

    @classmethod
    def for_view(cls, view) -> "BoardChanges":
        if getattr(view, "_board_changes", None) is None:
            view._board_changes = cls(view)
        return view._board_changes

    @property
    def registry(self):
        return getattr(self.view._ctx, "ontology_registry", None) or OntologyRegistry()

    def open(self, proposal) -> bool:
        from gui.components.dialogs.board_changes_dialog import BoardChangesDialog
        board = proposal.get("workspace_id") or 1
        if board != self.view.current_workspace_id:
            self.view._focus_graph_node("", board)
        if board != self.view.current_workspace_id:
            _notify("The board these suggestions were written for no longer exists.", "warning")
            return False
        if self.dialog is not None:
            self.dialog.close()
        dialog = self.dialog = BoardChangesDialog(self, proposal, self.view)
        dialog.destroyed.connect(lambda *_: self._closed(dialog))
        fit_to_screen(dialog).show()
        dialog.raise_()
        return True

    def _closed(self, dialog) -> None:
        if self.dialog is dialog:
            self.dialog = self._waiting = None

    # -- what the window asks ----------------------------------------------------------
    def added(self, card_id):
        """The card made from this suggestion, when it is on the board already."""
        return next((node for node in self.view.nodes.values()
                     if (node.entity_state or {}).get("suggestion_id") == card_id), None)

    def edit_state(self, edit) -> str:
        """"" when the edit can be applied, else why not."""
        node = self.view.nodes.get(edit["node_id"])
        if node is None:
            return "This card is no longer on the board."
        now = now_on_card(node)
        if all(now.get(key) == value for key, value in edit["after"].items()):
            return "Already applied."
        if any((now.get(key) or "") != (value or "") for key, value in edit["before"].items()):
            return "You changed this card after the suggestion was written."
        return ""

    # -- applying ------------------------------------------------------------------------
    def apply(self, chosen) -> bool:
        """``chosen``: {cards, edits, links, trace_id, workspace_id}. Saves highlights first when there are quotes."""
        if chosen["workspace_id"] != self.view.current_workspace_id:
            _notify("Open the board these suggestions were written for, then add them again.", "warning")
            return False
        quotes = [card for card in chosen["cards"] if card["type"] == E.QUOTE.value and self.added(card["id"]) is None]
        if not quotes:
            return self._finish(chosen, {})
        self._waiting = chosen
        notes = getattr(self.view._ctx, "reference_note_service", None)
        if notes is None or not self.runner(notes).start(
                "save_quotes", quotes=quotes, trace_id=chosen.get("trace_id") or "", project=notes.project_identity):
            return self._finish(chosen, {card["id"]: {"reason": "Highlights cannot be saved right now."} for card in quotes})
        return True

    def runner(self, notes):
        if self._runner is None:
            from core.services.knowledge.board_quote_saver import BoardQuoteSaver
            from gui.components.artifact_tasks import ArtifactTaskRunner
            proxy = SimpleNamespace(board_quotes=BoardQuoteSaver(notes), bus=getattr(self.view._ctx, "bus", None))
            self._runner = ArtifactTaskRunner(proxy, self, service_name="board_quotes")
            self._runner.completed.connect(self._saved)
            self._runner.failed.connect(self._failed)
        return self._runner

    def _saved(self, _operation) -> None:
        results, self._runner.result = self._runner.result or {}, None
        chosen, self._waiting = self._waiting, None
        if chosen:
            self._finish(chosen, results)

    def _failed(self, error) -> None:
        chosen, self._waiting = self._waiting, None
        if chosen:
            self._finish(chosen, {card["id"]: {"reason": str(error)} for card in chosen["cards"]})

    def _finish(self, chosen, highlights) -> bool:
        view = self.view
        if chosen["workspace_id"] != view.current_workspace_id:
            _notify("The board changed while the quotes were being highlighted. Open it again, then add the cards.", "warning")
            if self.dialog is not None:
                self.dialog.set_busy(False)
            return False
        view.save_state_for_undo()
        edits = [edit for edit in chosen["edits"] if not self.edit_state(edit)]
        for edit in edits:
            self._edit(edit)
        ends, new = {}, {}
        for card in chosen["cards"]:
            node = self.added(card["id"])
            if node is None:
                node, fresh = self._add(card, highlights.get(card["id"]) or {})
                if fresh:
                    new[card["id"]] = node
            ends[card["id"]] = node
        links = sum(self._link(link, ends) for link in chosen["links"])
        edited = [view.nodes[edit["node_id"]] for edit in edits]
        view._refresh_graph_annotations()               # connected cards get badges, which take room from the text
        for node in [*new.values(), *edited]:
            self._make_room(node)
        self._place(new, chosen["links"], ends)
        self._redraw(list(new.values()) or edited)
        self._report(len(new), len(edits), links, highlights)
        if self.dialog is not None:
            self.dialog.close()
        return True

    def _redraw(self, changed) -> None:
        view = self.view
        view._similarity_signature = None
        view.update_scene_bounds()
        view._mark_workspace_dirty(autosave=True)
        if changed:
            view.scene_obj.clearSelection()
            for node in changed:
                node.setSelected(True)
            view.centerOn(changed[0])

    @staticmethod
    def _make_room(node) -> None:
        """Make the card taller until its text is shown in full at a readable size."""
        def cramped():
            return node.text_item.toPlainText().endswith("...") or node.text_item.font().pointSize() < READABLE_PT
        while cramped() and node.base_height < MAX_CARD_H:
            node.base_height += 20
            node.refresh_layout()

    @staticmethod
    def _report(cards, edits, links, highlights) -> None:
        counts = ((cards, "card", "added"), (edits, "card", "updated"), (links, "connection", "added"))
        parts = [f"{count} {noun}{'' if count == 1 else 's'} {verb}" for count, noun, verb in counts if count]
        text = (", ".join(parts) or "Nothing new to add") + "."
        existing = sum(bool(result.get("existing")) for result in highlights.values())
        missed = [result["reason"] for result in highlights.values() if result.get("reason")]
        if existing:
            text += f" {existing} quote(s) were highlighted before; those highlights and their notes were kept."
        if missed:
            text += f" {len(missed)} quote(s) could not be highlighted: {missed[0]}"
        _notify(text, "warning" if missed else "success")

    # -- cards ---------------------------------------------------------------------------
    def _state(self, card) -> dict:
        return {"ai_generated": True, "is_verified": False, "origin": ORIGIN, "suggestion_id": card["id"]}

    def _add(self, card, saved):
        """(node, True when it is new). A quote that is on the board already is reused for the links."""
        view = self.view
        if card["type"] == E.QUOTE.value:
            model = self._quote_model(card, saved)
            if model.id in view.nodes:
                return view.nodes[model.id], False
            node = self._node(model.id, E.QUOTE.value, model.entity_properties, self._state(card), quote=model.quote,
                              note=model.note, width=model.width, height=model.height, pdf_path=model.pdf_path,
                              page_num=model.page_num, highlight_id=model.highlight_id, source_id=model.source_id)
        else:
            text = card["text"] + (f"\n\nNote: {card['note']}" if card.get("note") else "")
            blueprint = self.registry.get_entity_blueprint(card["type"])
            allowed = {item.key for item in board_type_guide.model_fields(blueprint)}
            fields = {key: value for key, value in (card.get("fields") or {}).items() if key in allowed}
            if card["type"] in MIRRORED:
                fields[MIRRORED[card["type"]]] = card["text"]
            _width, height = compute_node_dimensions("", text)
            node = self._node(card["id"], card["type"], {"text": text, "note_text": text, **fields}, self._state(card),
                              note=text, width=CARD_W, height=height, is_custom=True)
        view.nodes[node.node_id] = node
        view._emit_node_added(node_model_from_node(node, view.current_workspace_id))
        view._queue_background_embedding(node)
        return node, True

    def _quote_model(self, card, saved):
        """The same card a highlight dragged to the board gets, with the assistant's note on it."""
        source, highlight = card.get("source") or {}, saved.get("highlight")
        note = card.get("note") or ""           # the card shows this note even when an older highlight keeps its own
        row = {**highlight, "content": note} if highlight else {
            "id": card["id"], "text_content": card["text"], "content": note,
            "source_id": source.get("source_id"), "page_num": source.get("page"), "pdf_path": self._path(source)}
        model = self.view.workspace_annotation_service.node_model_from_annotation(row, self.view.current_workspace_id)
        if not highlight:
            model.highlight_id = None
            model.entity_properties.pop("highlight_id", None)
        model.entity_properties.setdefault("doc_name", source.get("doc_name") or "")
        return model

    def _path(self, source) -> str:
        lookup = getattr(self.view._pm(), "get_source_record", None)
        return ((lookup(source.get("source_id")) if lookup else None) or {}).get("path") or ""

    def _node(self, node_id, entity_type, properties, state, *, quote="", note="", **shape):
        from gui.workspace.workspace_items import Node
        view, registry = self.view, self.registry
        blueprint = registry.get_entity_blueprint(entity_type)
        props = blueprint.build_default_properties(properties)
        is_quote = entity_type == E.QUOTE.value
        node = Node(node_id, quote=quote, note=note, color=props.get("color") or "#2b2b2b", node_origin="ai",
                    is_verified=False, original_text=note, entity_type=blueprint.type_key, entity_properties=props,
                    entity_state=blueprint.build_default_state(state), ontology_registry=registry,
                    node_type_id=view.workspace_node_types.for_entity_type(
                        blueprint.type_key, has_source=is_quote, requires_source=is_quote),
                    node_type_registry=view.workspace_node_types, action_registry=getattr(view, "workspace_actions", None),
                    media_asset_service=getattr(view._ctx, "media_asset_service", None),
                    data_provider_registry=getattr(view._ctx, "data_provider_registry", None), **shape)
        view.scene_obj.addItem(node)
        node.refresh_layout()
        return node

    def _edit(self, edit) -> None:
        node, after = self.view.nodes[edit["node_id"]], dict(edit["after"])
        words = after.pop("text", None)
        if words is not None and MIRRORED.get(node.entity_type):
            after.setdefault(MIRRORED[node.entity_type], words)
        note = after.pop("note", None)
        node.entity_properties.update(after)
        node.entity_state["ai_edited"] = True
        if words is not None or note is not None:
            self.view._commit_node_text(node, words if words is not None else note)
        node.refresh_layout()
        self.view._emit_node_updated(node.node_id, {"entity_properties": dict(node.entity_properties)})

    # -- links ---------------------------------------------------------------------------
    def _link(self, link, ends) -> bool:
        from gui.workspace.workspace_items import Edge
        view = self.view
        source, target = (ends.get(link[end]) or view.nodes.get(link[end]) for end in ("source", "target"))
        if source is None or target is None or source is target:
            return False
        relation, turned = board_type_guide.valid_relation(
            self.registry, link["type"], source.entity_type or "", target.entity_type or "")
        if turned:
            source, target = target, source
        if any(edge.source_node is source and edge.dest_node is target and edge.relation_type == relation
               for edge in view.edges):
            return False
        blueprint = self.registry.get_relation_blueprint(relation)
        label = link.get("label") if relation == link["type"] else blueprint.display_name.lower()
        edge = Edge(source, target, label or "", link["id"], relation_type=relation,
                    relation_properties=blueprint.build_default_properties(
                        {"label": label or "", "description": link.get("note") or ""}),
                    relation_state=blueprint.build_default_state({**self._state(link)}))
        view.scene_obj.addItem(edge)
        view.edges.append(edge)
        view._emit_edge_added(edge_model_from_edge(edge))
        return True

    # -- layout --------------------------------------------------------------------------
    def _place(self, new, links, ends) -> None:
        """Rows of new cards in free space, right of the existing cards they connect to."""
        if not new:
            return
        view, fresh = self.view, set(new.values())
        old = [node for node in view.nodes.values() if node not in fresh]
        touched = [node for link in links for node in (ends.get(link["source"]) or view.nodes.get(link["source"]),
                                                       ends.get(link["target"]) or view.nodes.get(link["target"]))]
        anchors = [node for node in old if node in touched] or old
        rows, sizes = self._rows(new, links), {node: node.rect() for node in fresh}
        heights = [max(sizes[node].height() for node in row) for row in rows]
        widths = [sum(sizes[node].width() + GAP for node in row) - GAP for row in rows]
        if anchors:
            left = max(node.pos().x() + node.rect().width() for node in anchors) + GAP * 2
            top = min(node.pos().y() for node in anchors)
        else:
            center = view.mapToScene(view.viewport().rect().center())
            left, top = center.x() - max(widths) / 2, center.y() - sum(heights) / 2
        block = QRectF(left, top, max(widths), sum(heights) + GAP * (len(rows) - 1))
        taken = sorted((node.rect().translated(node.pos()) for node in old), key=lambda rect: rect.top())
        for rect in taken:
            if block.adjusted(-GAP, -GAP, GAP, GAP).intersects(rect):
                block.moveTop(rect.bottom() + GAP + 1)
        y = block.top()
        for row, height in zip(rows, heights):
            x = left
            for node in row:
                node.setPos(QPointF(x, y))
                x += sizes[node].width() + GAP
            y += height + GAP

    @staticmethod
    def _rows(new, links):
        """What a card supports or belongs to comes first, its evidence below; at most four cards in a row."""
        from gui.workspace.workspace_view import analysis_graph_layout
        items = [{"id": key, "type": node.entity_type, "title": str(index).zfill(3)}
                 for index, (key, node) in enumerate(new.items())]
        inside = [link for link in links if link["source"] in new and link["target"] in new]
        levels = {}
        for key, (x, y) in analysis_graph_layout(items, inside, 0, 0).items():
            levels.setdefault(y, []).append((x, key))
        rows = []
        for y in sorted(levels):
            row = [new[key] for _x, key in sorted(levels[y])]
            rows += [row[start:start + PER_ROW] for start in range(0, len(row), PER_ROW)]
        return rows
