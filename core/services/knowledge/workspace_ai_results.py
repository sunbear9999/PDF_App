"""Check and translate generative workspace tool output before the user sees it.

The model works with short card ids (n1, n2 …); ``id_map`` maps them back to real node
ids. Everything here is pure and defensive: ids the model invented are dropped, a group
needs two real cards, a card joins at most one group, and unknown problem kinds become
"other". Nothing is applied to the board here: the workspace shows the result for review.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional

MAX_WEAKPOINTS = 6
MAX_GROUPS = 5
MAX_LABEL_CHARS = 60
PROBLEM_LABELS = {
    "unsupported_claim": "Unsupported claim",
    "single_source": "Only one source",
    "unanswered_counter": "Counterargument not answered",
    "unanswered_question": "Question not answered",
    "vague_claim": "Too vague to check",
    "missing_link": "Missing connection",
    "contradiction": "Claims contradict",
    "other": "Other",
}
_CITATION = re.compile(r"\[(\s*n\d+(?:\s*[,;]\s*n\d+)*\s*)\]")


def _json(raw: Any) -> Optional[Dict[str, Any]]:
    if isinstance(raw, dict):
        return raw
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        from core.utils.json_utils import extract_and_heal_json
        ok, parsed = extract_and_heal_json(text)
        return parsed if ok and isinstance(parsed, dict) else None
    except Exception:
        try:
            parsed = json.loads(text)
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None


def _real_ids(values, id_map: Mapping[str, str]) -> List[str]:
    out = []
    for value in values if isinstance(values, list) else []:
        real = id_map.get(str(value).strip())
        if real and real not in out:
            out.append(real)
    return out


def _sentence(value) -> str:
    return " ".join(str(value or "").split())[:400]


def parse_weakpoints(raw: Any, id_map: Mapping[str, str]) -> Optional[List[Dict[str, Any]]]:
    """Rows of {problem, label, why, next_step, node_ids}; None when the output is not the schema."""
    data = _json(raw)
    if data is None or not isinstance(data.get("weakpoints"), list):
        return None
    rows = []
    for item in data["weakpoints"]:
        if not isinstance(item, dict) or not _sentence(item.get("why")):
            continue
        problem = str(item.get("problem") or "other").strip().lower()
        problem = problem if problem in PROBLEM_LABELS else "other"
        rows.append({"problem": problem, "label": PROBLEM_LABELS[problem], "why": _sentence(item.get("why")),
                     "next_step": _sentence(item.get("next_step")), "node_ids": _real_ids(item.get("cards"), id_map)})
        if len(rows) >= MAX_WEAKPOINTS:
            break
    return rows


def parse_groups(raw: Any, id_map: Mapping[str, str]) -> Optional[List[Dict[str, Any]]]:
    """Suggestions of {label, reason, node_ids}; None when the output is not the schema."""
    data = _json(raw)
    if data is None or not isinstance(data.get("groups"), list):
        return None
    used, groups = set(), []
    for item in data["groups"]:
        if not isinstance(item, dict):
            continue
        label = " ".join(str(item.get("label") or "").split())[:MAX_LABEL_CHARS]
        members = [node for node in _real_ids(item.get("cards"), id_map) if node not in used]
        if not label or len(members) < 2:
            continue
        used.update(members)
        groups.append({"label": label, "reason": _sentence(item.get("reason")), "node_ids": members})
        if len(groups) >= MAX_GROUPS:
            break
    return groups


def cite_cards(text: str, id_map: Mapping[str, str], titles: Mapping[str, str]) -> str:
    """Replace "[n3, n7]" with the cards' short titles so the reader knows what each point rests on."""
    def replace(match):
        names = []
        for short in re.split(r"[,;]", match.group(1)):
            real = id_map.get(short.strip())
            title = titles.get(real) if real else None
            names.append(f"“{title}”" if title else short.strip())
        return "[" + "; ".join(names) + "]"
    return _CITATION.sub(replace, str(text or ""))


def short_title(text: str, limit: int = 48) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"
