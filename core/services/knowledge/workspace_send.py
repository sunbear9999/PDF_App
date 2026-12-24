"""Turn Intelligence records into workspace graph payloads, and page an entity's mentions.

Used by Send to Workspace, the entity picker and Expand mentions. No Qt: a plugin or a
test can build the same payload. Payloads are ``WorkspaceIntent.IMPORT_GRAPH`` graphs with
``registered_types`` (ontology types kept, cards made by the user, not marked AI). Node
ids are the artifact ids, so sending the same record twice reuses the card on the board.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from core.models.artifact_reference import ArtifactRef
from core.models.intelligence_models import ArtifactQuery
from core.models.ontology_model import EntityType as E
from core.ontology import connect_suggestions
from core.ontology.intelligence_mapping import argument_role_for, ontology_type_for

MENTION_PAGE = 10
EVIDENCE_LIMIT = 3
REVIEW_STATES = ["unreviewed", "verified", "corrected"]
PREVIEW_PREFIX = "preview:"


def source_titles(project_manager) -> Dict[str, str]:
    titles = {}
    try:
        for source in project_manager.list_sources() or []:
            title = source.get("title") or os.path.splitext(os.path.basename(source.get("path") or ""))[0]
            titles[source.get("id")] = title
    except Exception:
        return {}
    return titles


def _page(row) -> Optional[int]:
    page = (row.get("locator") or {}).get("page")
    return page if isinstance(page, int) else None


def _source_fields(row, titles) -> Dict[str, Any]:
    source_id = row.get("source_id") or ""
    page = _page(row)
    return {"source_id": source_id, "canonical_source_id": source_id, "source_title": titles.get(source_id, ""),
            "pdf_path": row.get("source_path") or "", "page_num": page,
            "page_number": page + 1 if page is not None else None,
            "locator": dict(row.get("locator") or {}), "artifact_ref": ArtifactRef.from_value(row).to_dict()}


def node_for_row(row, node_types=None, titles=None) -> Dict[str, Any]:
    """One IMPORT_GRAPH entity for an artifact row."""
    titles = titles or {}
    entity_type = ontology_type_for(row)
    text = (row.get("exact_text") or "").strip()
    node = {"id": row["artifact_id"], "type": entity_type, "text": text, "title": text[:120],
            "artifact_ref": ArtifactRef.from_value(row).to_dict()}
    if entity_type == E.QUOTE.value:
        node.update(_source_fields(row, titles), exact_text=text, is_verbatim=True, evidence_role="context")
    elif entity_type == E.CLAIM.value:
        node.update(argument_role=argument_role_for(row), source_id=row.get("source_id") or "",
                    canonical_source_id=row.get("source_id") or "")
    else:
        node["intelligence_type"] = (row.get("metadata") or {}).get("entity_type") or ""
    if node_types is not None:
        has_source = entity_type == E.QUOTE.value
        node["node_type_id"] = node_types.for_entity_type(entity_type, has_source=has_source, requires_source=has_source)
    return node


def quote_for_mention(mention, titles=None, *, preview=False) -> Dict[str, Any]:
    """A Quote entity for one mention: its sentence when known, else its snippet."""
    titles = titles or {}
    text = (mention.get("sentence") or mention.get("context_snippet") or mention.get("exact_text") or "").strip()
    identity = (PREVIEW_PREFIX if preview else "") + mention["artifact_id"]
    node = {"id": identity, "type": E.QUOTE.value, "text": text, "title": text[:120], "exact_text": text,
            "is_verbatim": True, "evidence_role": "context", **_source_fields(mention, titles)}
    node["artifact_ref"] = ArtifactRef.from_value(mention).to_dict()
    return node


def mention_page(artifacts, entity_id: str, cursor: str = "", limit: int = MENTION_PAGE) -> Dict[str, Any]:
    """Up to ``limit`` mentions of a canonical entity with their sentences, ordered by document and page."""
    page = artifacts.query_artifacts(ArtifactQuery(
        artifact_types=["entity_mention"], parent_artifact_ids=[entity_id], statuses=["complete"],
        review_states=REVIEW_STATES, cursor=cursor, limit=max(1, min(int(limit), 50)), order_by="recent"))
    items = [dict(item) for item in page.get("items") or []]
    ids = sorted({(item.get("metadata") or {}).get("evidence_artifact_id") for item in items} - {None, ""})
    db = getattr(artifacts, "db", None)
    sentences = {row["artifact_id"]: row for row in db.list_artifacts_by_ids(ids)} if ids and db else {}
    for item in items:
        sentence = sentences.get((item.get("metadata") or {}).get("evidence_artifact_id")) or {}
        item["sentence"] = sentence.get("exact_text") or ""
    items.sort(key=lambda item: (str(item.get("source_id") or ""), _page(item) if _page(item) is not None else 1 << 30))
    return {"items": items, "next_cursor": page.get("next_cursor") or ""}


def _evidence_for(artifacts, row, limit) -> List[Dict[str, Any]]:
    kind = row.get("artifact_type")
    if kind == "entity":
        return mention_page(artifacts, row["artifact_id"], limit=limit)["items"]
    if kind in {"argument_unit", "claim"}:
        metadata = row.get("metadata") or {}
        ids = list(metadata.get("evidence_artifact_ids") or [])
        if metadata.get("evidence_artifact_id"):
            ids.append(metadata["evidence_artifact_id"])
        ids = [identity for identity in dict.fromkeys(ids) if identity != row.get("artifact_id")][:limit]
        db = getattr(artifacts, "db", None)
        return [dict(item, sentence=item.get("exact_text") or "") for item in (db.list_artifacts_by_ids(ids) if ids and db else [])]
    return []


MENTION_RELATION = "relation.references"


def mention_relation(registry, target_type: str) -> str:
    """A quote that mentions an entity: References when valid for that type, else Connection."""
    if registry is not None and registry.validate_relation(MENTION_RELATION, E.QUOTE.value, target_type):
        return MENTION_RELATION
    return "relation.basic"


def link_type(registry, source_type: str, target_type: str) -> str:
    """Evidence quote → record: claims and other argument targets take Smart connect's first
    choice (Supports); named entities are only mentioned, never "authored" or "supported"."""
    from core.ontology.type_groups import ARGUMENT_TARGETS
    if target_type not in ARGUMENT_TARGETS:
        return mention_relation(registry, target_type)
    ranked = connect_suggestions.suggest(registry, source_type, target_type) if registry is not None else []
    return ranked[0] if ranked else "relation.basic"


def build_send_graph(artifacts, rows, *, registry=None, node_types=None, titles=None,
                     with_evidence=False, evidence_limit=EVIDENCE_LIMIT) -> Dict[str, List[Dict[str, Any]]]:
    titles = titles or {}
    entities, relations, seen = [], [], set()
    rows = _with_sentences(artifacts, rows)
    for row in rows:
        if row.get("artifact_type") == "entity_mention":
            node = quote_for_mention(row, titles)
            if node_types is not None:
                node["node_type_id"] = node_types.for_entity_type(E.QUOTE.value, has_source=True, requires_source=True)
        else:
            node = node_for_row(row, node_types, titles)
        if node["id"] in seen:
            continue
        seen.add(node["id"])
        entities.append(node)
        if not with_evidence:
            continue
        for evidence in _evidence_for(artifacts, row, evidence_limit):
            quote = quote_for_mention(evidence, titles)
            if node_types is not None:
                quote["node_type_id"] = node_types.for_entity_type(E.QUOTE.value, has_source=True, requires_source=True)
            if quote["id"] not in seen:
                seen.add(quote["id"])
                entities.append(quote)
            relation = link_type(registry, E.QUOTE.value, node["type"])
            relations.append({"id": f"send:{quote['id']}:{node['id']}", "source": quote["id"], "target": node["id"],
                              "type": relation})
    return {"entities": entities, "relations": relations}


def _with_sentences(artifacts, rows):
    """Mentions get their evidence sentence, so a sent mention reads as a full quote."""
    rows = [dict(row) for row in rows]
    ids = sorted({(row.get("metadata") or {}).get("evidence_artifact_id") for row in rows
                  if row.get("artifact_type") == "entity_mention"} - {None, ""})
    db = getattr(artifacts, "db", None)
    sentences = {item["artifact_id"]: item for item in db.list_artifacts_by_ids(ids)} if ids and db else {}
    for row in rows:
        if row.get("artifact_type") == "entity_mention":
            row["sentence"] = (sentences.get((row.get("metadata") or {}).get("evidence_artifact_id")) or {}).get("exact_text") or ""
    return rows


class WorkspaceSendService:
    """What ``ArtifactTaskRunner`` calls off the Qt thread (it needs ``db`` and ``project_manager``)."""

    def __init__(self, artifacts, registry=None, node_types=None):
        self.artifacts, self.registry, self.node_types = artifacts, registry, node_types
        self.project_manager = getattr(artifacts, "project_manager", None)

    @property
    def db(self):
        return getattr(self.artifacts, "db", None)

    def send_graph(self, rows, with_evidence=False):
        return build_send_graph(self.artifacts, rows, registry=self.registry, node_types=self.node_types,
                                titles=source_titles(self.project_manager), with_evidence=with_evidence)

    def mention_page(self, entity_id, cursor="", limit=MENTION_PAGE):
        page = mention_page(self.artifacts, entity_id, cursor, limit)
        titles = source_titles(self.project_manager)
        page["quotes"] = [quote_for_mention(item, titles, preview=True) for item in page["items"]]
        page["titles"] = titles
        return page

    def entity_page(self, text="", entity_types=(), source_ids=(), review_states=(), order_by="mentions_desc",
                    cursor="", limit=25):
        """One page for the entity picker, with type counts for its filter."""
        from core.models.intelligence_models import SourceScope
        query = ArtifactQuery(source_scope=SourceScope(source_ids=list(source_ids)), text=str(text or "").strip(),
                              entity_types=list(entity_types), review_states=list(review_states) or REVIEW_STATES,
                              statuses=["complete"], current_only=True, order_by=order_by, cursor=cursor,
                              limit=max(1, min(int(limit), 100)), mention_limit=0)
        page = self.artifacts.query_entities(query)
        facets = {}
        if not cursor and self.db is not None:
            counted = ArtifactQuery(source_scope=query.source_scope, text=query.text, review_states=query.review_states,
                                    statuses=["complete"], current_only=True, mention_limit=0)
            facets = self.db.facet_counts(counted, "entity_type", entities=True)
        for row in page.get("items") or []:
            row["ontology_type"] = ontology_type_for(row)
        return {"items": list(page.get("items") or []), "next_cursor": page.get("next_cursor") or "",
                "facets": facets, "invalidated": bool(page.get("invalidated"))}
