"""Which document a card's evidence comes from: one identity, however the card was made.

A chart records its project source id, a quote saved from a highlight records a source id and
a file path, an older or imported quote may record only the path. All of them must count as one
document. A project source id wins, because a path changes when a project is moved. A card with
only a path borrows the id another card of the same graph records for that path, and falls back
to the path itself. Highlight ids are never documents.
"""
from __future__ import annotations

import os
from typing import Any, Dict, Iterable, Optional

SOURCE_ID_PREFIX = "source:"  # how project_manager and graph_db name documents


def _props(entity) -> Dict[str, Any]:
    return dict(getattr(entity, "properties", {}) or {})


def _reference(props) -> Dict[str, Any]:
    return props.get("artifact_ref") if isinstance(props.get("artifact_ref"), dict) else {}


def document_id(entity) -> Optional[str]:
    """The project source id a card records, or None. Other ids are not trusted as documents."""
    props = _props(entity)
    if props.get("canonical_source_id"):
        return str(props["canonical_source_id"])
    for value in (props.get("source_id"), _reference(props).get("source_id")):
        if value and str(value).startswith(SOURCE_ID_PREFIX):
            return str(value)
    return None


def path_key(entity) -> Optional[str]:
    props = _props(entity)
    for value in (props.get("pdf_path"), props.get("source_path"), _reference(props).get("source_path")):
        if value:
            return "path:" + os.path.normcase(os.path.normpath(str(value)))
    return None


def path_aliases(entities: Iterable[Any]) -> Dict[str, str]:
    """{path key: document id} from every card that records both."""
    aliases: Dict[str, str] = {}
    for entity in entities:
        path, identity = (path_key(entity), document_id(entity)) if entity is not None else (None, None)
        if path and identity:
            aliases[path] = min(identity, aliases.get(path, identity))  # stable whatever the card order
    return aliases


def source_key(entity, aliases: Optional[Dict[str, str]] = None) -> Optional[str]:
    """The document an item comes from, or None. Pass ``path_aliases`` of the graph when comparing cards."""
    identity = document_id(entity)
    if identity:
        return identity
    path = path_key(entity)
    if path:
        return (aliases or {}).get(path, path)
    props = _props(entity)
    fallback = props.get("source_id") or _reference(props).get("source_id")
    return str(fallback) if fallback else None
