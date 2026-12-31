"""Expand mentions: an entity's mentions as preview quotes in a column beside it.

Each click adds ``PAGE`` previews, grouped under a small header per document, and a
"Show 10 more" card while more exist. Previews have a dashed frame and ✓ Keep / ✕ Dismiss
on the card; the entity offers Keep all / Dismiss remaining. Previews persist with the
board but stay out of rollups until kept (``entity_state.preview``).

Mentions come from the canonical entity (``artifact_ref``) off the Qt thread. A card with
no canonical entity falls back to the live name scan (``_RefsWorker``), paged locally.
The column is placed in one pass: cards already in that column are sorted once and new
cards go into the first gap that fits, so nothing overlaps.
"""
from __future__ import annotations

import hashlib
import uuid

import shiboken6
from PySide6.QtCore import QObject, QPointF

from core.models.ontology_model import EntityType as E
from core.services.knowledge.workspace_send import MENTION_PAGE, PREVIEW_PREFIX, mention_relation, quote_for_mention
from gui.icons import with_icon

PAGE = MENTION_PAGE
COLUMN_GAP = 80
CARD_W, CARD_H, HEADER_H, MORE_H, SPACING = 280, 110, 34, 44, 12
EXPANDABLE = {E.PERSON_ORG.value, E.CONCEPT.value, E.LANGUAGE.value, E.METHOD.value, E.TIMELINE_EVENT.value}
KIND_QUOTE, KIND_HEADER, KIND_MORE = "quote", "header", "more"
ACTION_KEEP, ACTION_DISMISS, ACTION_MORE = "preview.keep", "preview.dismiss", "preview.more"
ACTION_KEEP_ALL, ACTION_DISMISS_ALL = "preview.keep_all", "preview.dismiss_all"


def is_preview(node):
    return bool((getattr(node, "entity_state", {}) or {}).get("preview"))


def preview_kind(node):
    return (getattr(node, "entity_state", {}) or {}).get("preview_kind", "")


def previews_of(view, entity_id):
    return [n for n in view.nodes.values() if is_preview(n) and n.entity_state.get("preview_of") == entity_id]


def can_expand(node):
    return getattr(node, "entity_type", "") in EXPANDABLE and not is_preview(node)


def card_actions(node):
    """Clickable chips a card shows for previews (used by ``card_blocks``)."""
    if is_preview(node):
        kind = preview_kind(node)
        if kind == KIND_QUOTE:
            return [("Keep", ACTION_KEEP, "badge_for"), ("Dismiss", ACTION_DISMISS, "badge_against")]
        if kind == KIND_MORE:
            return [("Show 10 more", ACTION_MORE, "badge_neutral")]
        return []
    expansion = (getattr(node, "entity_state", {}) or {}).get("mention_expansion") or {}
    if expansion.get("shown"):
        return [("Keep all", ACTION_KEEP_ALL, "badge_for"), ("Dismiss remaining", ACTION_DISMISS_ALL, "badge_against")]
    return []


# -- layout -------------------------------------------------------------------
def column_slots(view, entity, heights, start_y=None, exclude=()):
    """Top-left points for cards of ``heights`` in the column right of ``entity``, avoiding overlap."""
    left = entity.pos().x() + entity.rect().width() + COLUMN_GAP
    right = left + CARD_W
    excluded = set(exclude)
    blocked = sorted(
        (n.pos().y(), n.pos().y() + n.rect().height()) for n in view.nodes.values()
        if n is not entity and n.node_id not in excluded
        and n.pos().x() < right + SPACING and n.pos().x() + n.rect().width() > left - SPACING)
    y = entity.pos().y() if start_y is None else start_y
    slots, index = [], 0
    for height in heights:
        while True:
            while index < len(blocked) and blocked[index][1] + SPACING <= y:
                index += 1
            if index < len(blocked) and blocked[index][0] < y + height + SPACING:
                y = blocked[index][1] + SPACING
                continue
            break
        slots.append(QPointF(left, y))
        y += height + SPACING
    return slots


# -- scan fallback ------------------------------------------------------------
def mentions_from_scan(references, pm=None):
    """Turn ``_RefsWorker`` references into mention dicts like canonical ones."""
    rows = []
    for ref in references or []:
        path = ref.get("doc_path") or ref.get("pdf_path") or ""
        source = (pm.get_source_record_by_path(path) if pm and path else None) or {}
        for occurrence in ref.get("occurrences") or []:
            page, context = occurrence.get("page_num"), occurrence.get("context") or ""
            digest = hashlib.sha1(f"{path}|{page}|{context}".encode()).hexdigest()[:16]
            rows.append({"artifact_id": "scan-" + digest, "source_id": source.get("id") or "", "source_path": path,
                         "locator": {"page": page} if isinstance(page, int) else {}, "context_snippet": context,
                         "exact_text": context})
    return rows


class MentionExpansion(QObject):
    """One per view; created on first use."""

    def __init__(self, view):
        super().__init__(view if isinstance(view, QObject) else None)
        self.view = view
        self._runner = None
        self._scans = {}          # entity id → remaining scanned mentions (fallback path)
        self._pending = None

    @classmethod
    def for_view(cls, view):
        existing = getattr(view, "_mention_expansion", None)
        if existing is None:
            existing = view._mention_expansion = cls(view)
        return existing

    def _ctx(self):
        return getattr(self.view, "_ctx", None)

    def runner(self):
        if self._runner is None:
            from gui.components.send_to_workspace import send_runner
            self._runner = send_runner(self._ctx(), self)
            self._runner.completed.connect(self._page_ready)
            self._runner.failed.connect(self._failed)
        return self._runner

    # -- reading --------------------------------------------------------------
    def expand(self, entity):
        if entity is None or not can_expand(entity):
            return False
        artifact = ((entity.entity_properties or {}).get("artifact_ref") or {}).get("artifact_id")
        state = dict((entity.entity_state or {}).get("mention_expansion") or {})
        if state.get("done"):
            self._status("Every mention is already shown.")
            return False
        self._pending = entity.node_id
        if artifact:
            return self.runner().start("mention_page", entity_id=artifact, cursor=state.get("cursor", ""), limit=PAGE)
        return self._expand_by_scan(entity)

    def _expand_by_scan(self, entity):
        if entity.node_id in self._scans:
            self._show_scanned(entity)
            return True
        pm = getattr(self._ctx(), "project_manager", None)
        name = ((entity.entity_properties or {}).get("text") or entity.note or entity.quote or "").strip()
        if pm is None or not name:
            return False
        from core.services.content.deterministic_extractor_service import _RefsWorker
        worker = _RefsWorker(name, entity.entity_type or "", pm)
        self._worker = worker

        def done(_name, _type, references, node_id=entity.node_id):
            self._worker = None
            if not shiboken6.isValid(self.view):
                return
            node = self.view.nodes.get(node_id)
            if node is not None:
                self._scans[node_id] = mentions_from_scan(references, pm)
                self._show_scanned(node)
        worker.finished.connect(done)
        worker.start()
        self._status("Scanning project documents for this name…")
        return True

    def _show_scanned(self, entity):
        remaining = self._scans.get(entity.node_id) or []
        page, self._scans[entity.node_id] = remaining[:PAGE], remaining[PAGE:]
        titles = {}
        try:
            titles = {s.get("id"): s.get("title") or "" for s in self._ctx().project_manager.list_sources()}
        except Exception:
            pass
        quotes = [quote_for_mention(row, titles, preview=True) for row in page]
        self.place(entity, quotes, has_more=bool(self._scans[entity.node_id]), cursor="")

    def _page_ready(self, operation):
        if operation != "mention_page":
            return
        result, self._runner.result = self._runner.result or {}, None
        entity = self.view.nodes.get(self._pending)
        if entity is not None:
            self.place(entity, result.get("quotes") or [], has_more=bool(result.get("next_cursor")),
                       cursor=result.get("next_cursor") or "")

    def _failed(self, error):
        self._status(f"Could not read mentions: {error}")

    def _status(self, text):
        try:
            from core.services.notifications import notify
            notify(text, "info", key="workspace.expand_mentions")
        except Exception:
            pass

    # -- placing --------------------------------------------------------------
    def place(self, entity, quotes, has_more, cursor):
        """Create preview cards for ``quotes`` below the entity's existing previews; one undo step."""
        view = self.view
        existing = previews_of(view, entity.node_id)
        for node in [n for n in existing if preview_kind(n) == KIND_MORE]:
            view.delete_node(node)
        existing = previews_of(view, entity.node_id)
        known = {n.node_id for n in existing}
        quotes = [q for q in quotes if q["id"] not in known and q["id"] not in view.nodes]
        if not quotes and not has_more:
            self._finish(entity, existing, cursor, done=True)
            self._status("No more mentions to show.")
            return []
        view.save_state_for_undo()
        headers = {n.entity_properties.get("source_key") for n in existing if preview_kind(n) == KIND_HEADER}
        plan = []
        for quote in quotes:
            key = quote.get("source_id") or quote.get("pdf_path") or ""
            if key not in headers:
                headers.add(key)
                plan.append((KIND_HEADER, {"source_key": key, "text": quote.get("source_title") or key or "Unknown document"}))
            plan.append((KIND_QUOTE, quote))
        if has_more:
            plan.append((KIND_MORE, {"text": "Show 10 more mentions"}))
        bottom = max((n.pos().y() + n.rect().height() + SPACING for n in existing), default=None)
        heights = [{KIND_HEADER: HEADER_H, KIND_MORE: MORE_H}.get(kind, CARD_H) for kind, _ in plan]
        slots = column_slots(view, entity, heights, start_y=bottom, exclude=known)
        created = [self._make(entity, kind, data, slot) for (kind, data), slot in zip(plan, slots)]
        self._finish(entity, existing + created, cursor, done=not has_more)
        view._refresh_graph_annotations()
        view._mark_workspace_dirty(autosave=True)
        if hasattr(view, "update_scene_bounds"):
            view.update_scene_bounds()
        return created

    def _finish(self, entity, previews, cursor, done):
        shown = sum(1 for n in previews if preview_kind(n) == KIND_QUOTE)
        entity.entity_state = {**dict(entity.entity_state or {}),
                               "mention_expansion": {"cursor": cursor, "shown": shown, "done": done}}
        entity.refresh_layout()
        entity.update()

    def _make(self, entity, kind, data, slot):
        from gui.workspace.workspace_items import Edge, Node
        view = self.view
        registry = getattr(view._ctx, "ontology_registry", None)
        state = {"preview": True, "preview_of": entity.node_id, "preview_kind": kind,
                 "is_verified": True, "ai_generated": False, "origin": "mention_expansion"}
        if kind == KIND_QUOTE:
            blueprint = registry.get_entity_blueprint(E.QUOTE.value)
            props = blueprint.build_default_properties({k: v for k, v in data.items() if k not in {"id", "type"}})
            node = Node(data["id"], quote=data.get("exact_text", ""), note="", color="#3d4f5c", width=CARD_W, height=CARD_H,
                        pdf_path=data.get("pdf_path") or None, page_num=data.get("page_num"),
                        node_type_id=view.workspace_node_types.for_entity_type(E.QUOTE.value, has_source=True, requires_source=True),
                        entity_type=blueprint.type_key, source_id=data.get("source_id") or None,
                        entity_properties=props, entity_state=state, **self._node_kwargs())
        else:
            blueprint = registry.get_entity_blueprint(E.TEXT.value)
            props = blueprint.build_default_properties({"text": data["text"], "source_key": data.get("source_key", "")})
            node = Node(f"{PREVIEW_PREFIX}{kind}:{uuid.uuid4()}", quote="", note=data["text"], color="#2b3a42",
                        is_custom=True, width=CARD_W, height=HEADER_H if kind == KIND_HEADER else MORE_H,
                        node_type_id="workspace.node.text", entity_type=blueprint.type_key,
                        entity_properties=props, entity_state=state, **self._node_kwargs())
        view.scene_obj.addItem(node)
        node.setPos(slot)
        view.nodes[node.node_id] = node
        if kind == KIND_QUOTE:
            relation = mention_relation(registry, entity.entity_type)
            blueprint = registry.get_relation_blueprint(relation)
            edge = Edge(node, entity, "mentions", relation_type=relation, weight=1,
                        relation_properties=blueprint.build_default_properties({"label": "mentions", "line_style": "dot"}),
                        relation_state={"origin": "mention_expansion", "preview": True})
            view.scene_obj.addItem(edge)
            view.edges.append(edge)
        node.refresh_layout()
        return node

    def _node_kwargs(self):
        view = self.view
        return {"node_type_registry": view.workspace_node_types, "action_registry": getattr(view, "workspace_actions", None),
                "ontology_registry": getattr(view._ctx, "ontology_registry", None),
                "media_asset_service": getattr(view._ctx, "media_asset_service", None),
                "data_provider_registry": getattr(view._ctx, "data_provider_registry", None)}

    # -- keep / dismiss -------------------------------------------------------
    def keep(self, node, checkpoint=True):
        if not is_preview(node) or preview_kind(node) != KIND_QUOTE:
            return False
        if checkpoint:
            self.view.save_state_for_undo()
        entity_id = node.entity_state.get("preview_of")
        node.entity_state = {k: v for k, v in node.entity_state.items() if not k.startswith("preview")}
        node.entity_state.update(origin="human", expanded_from=entity_id)
        for edge in node.edges:
            if (edge.relation_state or {}).get("preview"):
                edge.relation_state = {k: v for k, v in edge.relation_state.items() if k != "preview"}
        node.refresh_layout()
        node.update()
        self._after_change(checkpoint)
        return True

    def dismiss(self, node, checkpoint=True):
        if not is_preview(node):
            return False
        if checkpoint:
            self.view.save_state_for_undo()
        entity_id = node.entity_state.get("preview_of")
        self.view.delete_node(node)
        self._drop_empty_headers(entity_id)
        self._after_change(checkpoint)
        return True

    def keep_all(self, entity):
        quotes = [n for n in previews_of(self.view, entity.node_id) if preview_kind(n) == KIND_QUOTE]
        if not quotes:
            return 0
        self.view.save_state_for_undo()
        for node in quotes:
            self.keep(node, checkpoint=False)
        self._after_change(True)
        return len(quotes)

    def dismiss_all(self, entity):
        previews = previews_of(self.view, entity.node_id)
        if not previews:
            return 0
        self.view.save_state_for_undo()
        for node in previews:
            self.view.delete_node(node)
        entity.entity_state = {k: v for k, v in (entity.entity_state or {}).items() if k != "mention_expansion"}
        entity.refresh_layout()
        self._after_change(True)
        return len(previews)

    def _drop_empty_headers(self, entity_id):
        previews = previews_of(self.view, entity_id)
        quotes = [n for n in self.view.nodes.values()
                  if (is_preview(n) and preview_kind(n) == KIND_QUOTE and n.entity_state.get("preview_of") == entity_id)
                  or (n.entity_state or {}).get("expanded_from") == entity_id]
        live = {n.entity_properties.get("source_id") or n.entity_properties.get("pdf_path") or "" for n in quotes}
        for node in previews:
            if preview_kind(node) == KIND_HEADER and node.entity_properties.get("source_key") not in live:
                self.view.delete_node(node)

    def _after_change(self, persist):
        if persist:
            self.view._refresh_graph_annotations()
            self.view._mark_workspace_dirty(autosave=True)

    def handle_action(self, node, action):
        entity = self.view.nodes.get((node.entity_state or {}).get("preview_of")) if is_preview(node) else node
        if action == ACTION_KEEP:
            return self.keep(node)
        if action == ACTION_DISMISS:
            return self.dismiss(node)
        if action == ACTION_MORE and entity is not None:
            return self.expand(entity)
        if action == ACTION_KEEP_ALL:
            return self.keep_all(node)
        if action == ACTION_DISMISS_ALL:
            return self.dismiss_all(node)
        return False


def add_menu_items(menu, view, node):
    """Node right-click entries."""
    if can_expand(node):
        expansion = MentionExpansion.for_view(view)
        with_icon(menu.addAction("Expand Mentions (10 at a time)"), "search").triggered.connect(lambda: expansion.expand(node))
        if previews_of(view, node.node_id):
            with_icon(menu.addAction("Keep All Previews"), "check").triggered.connect(lambda: expansion.keep_all(node))
            with_icon(menu.addAction("Dismiss Remaining Previews"), "close").triggered.connect(lambda: expansion.dismiss_all(node))
    elif is_preview(node) and preview_kind(node) == KIND_QUOTE:
        expansion = MentionExpansion.for_view(view)
        with_icon(menu.addAction("Keep Preview"), "check").triggered.connect(lambda: expansion.keep(node))
        with_icon(menu.addAction("Dismiss Preview"), "close").triggered.connect(lambda: expansion.dismiss(node))
