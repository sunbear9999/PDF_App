"""Long items in the vector index: one vector per part, all of them pointing at the same item.

The first part keeps the item's own id, so everything that looks a vector up by id still works;
the others are ``<id>#part1``, ``#part2``… Each records ``artifact_id``, its place (``part`` of
``parts``) and its characters in the item's text (``part_start``/``part_end``). Search results are
collapsed to the best part of each item. The number of parts is stored with the vectors, so an
index can be checked without knowing how the text was cut.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Set

from core.services.ai.embedding_batches import SPLIT_VERSION

SEPARATOR = "#part"
READ_BATCH = 500


def part_id(artifact_id: str, index: int) -> str:
    return artifact_id if index == 0 else f"{artifact_id}{SEPARATOR}{index}"


def item_id(vector_id: str) -> str:
    base, mark, number = str(vector_id).rpartition(SEPARATOR)
    return base if mark and number.isdigit() else str(vector_id)


def part_metadata(part, index: int, count: int, locator: Dict[str, Any], length: int) -> Dict[str, Any]:
    """What tells one part from the others; the position in the document moves with it when that is certain."""
    meta = {"part": index, "parts": count, "part_start": part.start, "part_end": part.end}
    first, last = locator.get("char_start"), locator.get("char_end")
    if isinstance(first, int) and isinstance(last, int) and last - first == length:
        meta.update(start=first + part.start, end=first + part.end)
    return meta


def present_ids(collection, ids: Iterable[str]) -> Set[str]:
    """Which of these vectors the index really holds. An index that cannot be read holds none."""
    wanted, present = list(ids), set()
    for start in range(0, len(wanted), READ_BATCH):
        try:
            response = collection.get(ids=wanted[start:start + READ_BATCH], include=[])
        except Exception:
            continue
        if isinstance(response, dict):
            present.update(str(value) for value in response.get("ids") or [])
    return present


def split_items(collection, source_id: str) -> Dict[str, List[str]]:
    """{item id: its vector ids} for the items of a source that were stored in parts."""
    return {item: ids for item, (ids, _whole) in _groups(collection, source_id).items()}


def broken_items(collection, source_id: str) -> Set[str]:
    """Split items with a missing part, or cut by older rules."""
    return {item for item, (_ids, whole) in _groups(collection, source_id).items() if not whole}


def _groups(collection, source_id: str) -> Dict[str, tuple]:
    try:
        response = collection.get(where={"$and": [{"source_id": source_id}, {"parts": {"$gt": 1}}]}, include=["metadatas"])
    except TypeError:                   # a store without filters holds no parts either
        return {}
    if not isinstance(response, dict):
        return {}
    found: Dict[str, Dict[str, Any]] = {}
    for vector_id, meta in zip(response.get("ids") or [], response.get("metadatas") or []):
        group = found.setdefault(item_id(vector_id), {"ids": [], "have": set(), "want": set(), "versions": set()})
        group["ids"].append(str(vector_id))
        group["have"].add(int(meta.get("part") or 0))
        group["want"].add(int(meta["parts"]))
        group["versions"].add(str(meta.get("split_version") or ""))
    return {item: (group["ids"], len(group["want"]) == 1 and group["have"] == set(range(min(group["want"])))
                   and group["versions"] == {SPLIT_VERSION}) for item, group in found.items()}


def checked_whole(collection, ids: List[str]) -> Set[str]:
    """Long items whose vector is known to stand for the whole text (made since texts are no longer shortened)."""
    whole = set()
    for start in range(0, len(ids), READ_BATCH):
        response = collection.get(ids=ids[start:start + READ_BATCH], include=["metadatas"])
        if isinstance(response, dict):
            whole.update(str(vector_id) for vector_id, meta in zip(response.get("ids") or [], response.get("metadatas") or [])
                         if (meta or {}).get("split_version") == SPLIT_VERSION)
    return whole


def collapse(payload):
    """A Chroma-shaped search result with each item once, by its nearest part."""
    ids = ((payload or {}).get("ids") or [[]])[0]
    if not any(SEPARATOR in str(value) for value in ids):
        return payload
    seen, keep = set(), []
    for index, vector_id in enumerate(ids):         # nearest first
        if item_id(vector_id) not in seen:
            seen.add(item_id(vector_id))
            keep.append(index)
    result = {name: [[rows[0][index] for index in keep if index < len(rows[0])]]
              if isinstance(rows, list) and rows and isinstance(rows[0], list) else rows for name, rows in payload.items()}
    result["ids"] = [[item_id(value) for value in result["ids"][0]]]
    return result
