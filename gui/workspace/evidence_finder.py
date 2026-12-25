"""🔎 Find Evidence: candidate passages for a Claim or Question card.

Right-click a Claim or Question (or select one and press the toolbar button): the
card's text goes to ``EvidenceCandidateService.find`` off the Qt thread (semantic +
keyword retrieval over the project index, then the small cross-encoder reranker when
installed). The results dialog lists the passages with Jump to Source and Add to
board; an added passage becomes a source-backed Quote card in a column beside the
target, optionally connected (Supports / Contradicts for a claim, Answers for a
question). Nothing is judged automatically: the user reads and decides.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

from PySide6.QtCore import QObject

from core.models.ontology_model import EntityType as E
from core.models.ontology_model import RelationType as R
from gui.icons import with_icon
from gui.utils.window_fit import fit_to_screen

TARGET_TYPES = {E.CLAIM.value, E.QUESTION.value}
LIMIT = 12
LINKS = {  # target type -> (label, relation) choices offered per candidate
    E.CLAIM.value: (("Supports", R.SUPPORTS.value), ("Contradicts", R.CONTRADICTS.value)),
    E.QUESTION.value: (("Answers", R.ANSWERS.value),),
}


def can_find(node) -> bool:
    return node is not None and getattr(node, "entity_type", None) in TARGET_TYPES


def query_for(node) -> str:
    from gui.workspace.section_outline import card_text
    return card_text(node)


def board_artifacts(view):
    """Artifact ids and texts of the source-backed cards already on the board."""
    ids, texts = [], []
    for node in view.nodes.values():
        ref = (getattr(node, "entity_properties", None) or {}).get("artifact_ref") or {}
        if ref.get("artifact_id"):
            ids.append(ref["artifact_id"])
        if getattr(node, "quote", ""):
            texts.append(node.quote)
    return ids, texts


class EvidenceFinder(QObject):
    """One per view; created on first use."""

    def __init__(self, view):
        super().__init__(view if isinstance(view, QObject) else None)
        self.view = view
        self._runner = None
        self.dialog = None
        self._target = None

    @classmethod
    def for_view(cls, view) -> "EvidenceFinder":
        finder = getattr(view, "_evidence_finder", None)
        if finder is None:
            finder = view._evidence_finder = cls(view)
        return finder

    def _ctx(self):
        return getattr(self.view, "_ctx", None)

    def runner(self):
        if self._runner is None:
            from core.services.knowledge.evidence_candidates import EvidenceCandidateService
            from gui.components.artifact_tasks import ArtifactTaskRunner
            ctx = self._ctx()
            retrieval = getattr(ctx, "hybrid_retrieval_service", None)
            service = EvidenceCandidateService(retrieval) if retrieval is not None else None
            if service is not None:
                # Retrieval embeds and reranks for a second or two; every statement is already
                # serialized by the shared connection, so the GUI is not blocked meanwhile.
                service.manages_project_locks = True
            proxy = SimpleNamespace(evidence_candidates=service, bus=getattr(ctx, "bus", None))
            self._runner = ArtifactTaskRunner(proxy, self, service_name="evidence_candidates")
            self._runner.completed.connect(self._ready)
            self._runner.failed.connect(self._failed)
        return self._runner

    # -- running ------------------------------------------------------------------
    def find_selected(self) -> bool:
        selected = [n for n in self.view.scene_obj.selectedItems() if n in self.view.nodes.values() and can_find(n)]
        if not selected:
            _notify("Select a Claim or Question card first, then Find Evidence.")
            return False
        return self.find(selected[0])

    def find(self, node) -> bool:
        if not can_find(node):
            return False
        query = query_for(node)
        if len(query) < 3:
            _notify("This card has no text to search with yet.")
            return False
        ids, texts = board_artifacts(self.view)
        self._target = node.node_id
        dialog = self._dialog()
        dialog.start(node, query)
        from core.services.knowledge.workspace_preferences import preferences
        prefs = preferences(self._ctx())
        limit = prefs.get("find_evidence_results") if prefs is not None else LIMIT
        if not self.runner().start("find", query=query, board_artifact_ids=ids, on_board_texts=texts, limit=limit):
            dialog.show_error("Search is unavailable: open a project with an index first.")
            return False
        return True

    def _dialog(self):
        from gui.components.dialogs.evidence_candidates_dialog import EvidenceCandidatesDialog
        if self.dialog is None:
            self.dialog = EvidenceCandidatesDialog(self._ctx(), self, self.view)
            self.dialog.destroyed.connect(lambda *_: setattr(self, "dialog", None))
        fit_to_screen(self.dialog).show()
        self.dialog.raise_()
        return self.dialog

    def _ready(self, operation):
        if operation != "find":
            return
        result, self._runner.result = self._runner.result or {}, None
        if self.dialog is not None:
            self.dialog.show_results(result)

    def _failed(self, error):
        if self.dialog is not None:
            self.dialog.show_error(f"Search failed: {error}")

    # -- adding -------------------------------------------------------------------
    def target(self):
        return self.view.nodes.get(self._target) if self._target else None

    def add(self, item, relation=None):
        """Put ``item`` on the board beside the target as a Quote card; one undo step. Returns the card."""
        target = self.target()
        if target is None:
            _notify("The card you searched from is no longer on the board.")
            return None
        view = self.view
        view.save_state_for_undo()
        node = view.nodes.get(item["artifact_id"]) or self._make_quote(target, item)
        linked = False
        if relation and not any({e.source_node, e.dest_node} == {node, target} and e.relation_type == relation for e in node.edges):
            linked = self._connect(node, target, relation)
        item["on_board"] = True
        view.scene_obj.clearSelection()
        node.setSelected(True)
        view.centerOn(node)
        view._refresh_graph_annotations()
        view._mark_workspace_dirty(autosave=True)
        if hasattr(view, "update_scene_bounds"):
            view.update_scene_bounds()
        if relation and not linked:
            _notify("Added the quote; that connection type is not allowed here, so it was left unlinked.")
        return node

    def _make_quote(self, target, item):
        from core.services.knowledge.workspace_send import quote_for_mention
        from gui.workspace.mention_expansion import CARD_H, CARD_W, column_slots
        from gui.workspace.workspace_items import Node
        view = self.view
        registry = getattr(view._ctx, "ontology_registry", None)
        data = quote_for_mention({**item, "exact_text": item["text"]}, {item.get("source_id"): item.get("source_title")})
        blueprint = registry.get_entity_blueprint(E.QUOTE.value)
        props = blueprint.build_default_properties({k: v for k, v in data.items() if k not in {"id", "type"}})
        state = {"is_verified": True, "ai_generated": False, "origin": "find_evidence", "found_for": target.node_id}
        node = Node(item["artifact_id"], quote=item["text"], note="", color="#3d4f5c", width=CARD_W, height=CARD_H,
                    pdf_path=data.get("pdf_path") or None, page_num=data.get("page_num"),
                    node_type_id=view.workspace_node_types.for_entity_type(E.QUOTE.value, has_source=True, requires_source=True),
                    entity_type=blueprint.type_key, source_id=data.get("source_id") or None,
                    entity_properties=props, entity_state=state,
                    node_type_registry=view.workspace_node_types, action_registry=getattr(view, "workspace_actions", None),
                    ontology_registry=registry, media_asset_service=getattr(view._ctx, "media_asset_service", None),
                    data_provider_registry=getattr(view._ctx, "data_provider_registry", None))
        view.scene_obj.addItem(node)
        node.setPos(column_slots(view, target, [CARD_H])[0])
        view.nodes[node.node_id] = node
        node.refresh_layout()
        return node

    def _connect(self, node, target, relation) -> bool:
        from gui.workspace.workspace_items import Edge
        registry = getattr(self.view._ctx, "ontology_registry", None)
        validate = getattr(registry, "validate_relation", None)
        try:
            if callable(validate) and not validate(relation, node.entity_type, target.entity_type):
                return False
        except Exception:
            pass
        blueprint = registry.get_relation_blueprint(relation)
        label = relation.split(".")[-1].replace("_", " ")
        edge = Edge(node, target, label, str(uuid.uuid4()), relation_type=relation, weight=1,
                    relation_properties=blueprint.build_default_properties({"label": label}),
                    relation_state={"origin": "find_evidence"})
        self.view.scene_obj.addItem(edge)
        self.view.edges.append(edge)
        return True


def _notify(text: str) -> None:
    try:
        from core.services.notifications import notify
        notify(text, "info", key="workspace.find_evidence")
    except Exception:
        pass


def install(view, layout, button_style: str):
    """The toolbar button and its action (KeySpec ``workspace.find_evidence``)."""
    from PySide6.QtWidgets import QPushButton
    from gui.components.artifact_actions import bind_artifact_action
    finder = EvidenceFinder.for_view(view)
    button = with_icon(QPushButton("Find Evidence"), "search")
    button.setStyleSheet(button_style)
    button.setToolTip("Select a Claim or Question, then list passages from the project that may support, "
                      "undercut or answer it (semantic search + reranker). Candidates only.")
    button.clicked.connect(lambda _=False: finder.find_selected())
    bind_artifact_action(getattr(view, "_ctx", None), view, "workspace.find_evidence", "Find Evidence",
                         finder.find_selected, "toolbar:workspace", widget=button)
    row1 = view.row1_widget.layout() if getattr(view, "row1_widget", None) is not None else None
    anchor = getattr(view, "btn_recenter", None)
    if row1 is not None and anchor is not None and row1.indexOf(anchor) >= 0:
        row1.insertWidget(row1.indexOf(anchor) + 1, button)   # main row: always visible
    else:
        layout.addWidget(button)
    view.btn_find_evidence = button
    return button


def add_menu_items(menu, view, node) -> None:
    if can_find(node):
        finder = EvidenceFinder.for_view(view)
        noun = "answer this question" if node.entity_type == E.QUESTION.value else "support or undercut this claim"
        action = with_icon(menu.addAction("Find Evidence…"), "search")
        action.setToolTip(f"List passages from the project that may {noun}.")
        action.triggered.connect(lambda: finder.find(node))
