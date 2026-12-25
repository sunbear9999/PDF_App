"""The project manifest: read it, show it to a model in few words, and merge the model's changes.

The model answers with one change per line (``SET Core Thesis = …``, ``ADD Open Questions = …``,
``REMOVE … = …`` or ``NONE``), so existing entries are never retyped or lost. Text that only repeats the
instructions ("<the project's actual thesis…>", "a general description of the project's goals") is never
saved, and is dropped from manifests that already contain it. The manifest is about the project's subject, so
advice on how to research or write is refused, as is a last line the model did not finish.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Tuple

from core.services.knowledge.board_card_text import clean, cut
from core.services.knowledge.board_prompts import EXAMPLE_TEXTS
from core.utils.context_budget import estimate_tokens

SECTIONS = ("Core Thesis", "Goals", "Major Topics", "Decisions", "Open Questions")
SINGLE = {"core thesis", "thesis", "title", "goal", "main goal", "main_goal"}
MAX_CHANGES, MAX_ITEM_CHARS, MAX_KEY_CHARS = 12, 260, 60
_CHANGE = re.compile(r"^\W*(SET|ADD|REMOVE)\s+([^=:]{2,60}?)\s*[=:]\s*(.+)$", re.I)
_NONE = re.compile(r"^\W*(NONE|NO[ _]CHANGES?)\b", re.I)
# Copied instructions. Only wording that can come from a prompt: a user's own entry is never matched.
_TEMPLATE = re.compile(
    r"^(?:\.{2,}|…|topic [a-z]|sub [0-9])$"
    r"|^(?:an?|the)?\s*(?:general|brief|short|one[- ]sentence|concise)?\s*(?:description|summary|statement)\s+of\s+"
    r"(?:the|your|this)\s+(?:project|research)(?:['’]?s)?(?:\s+(?:main|overall))?"
    r"(?:\s+(?:goals?|aims?|objectives?|purpose|scope|thesis))?\s*\.?$"
    r"|^<(?:the project's actual thesis|a real (?:sub)?topic|a specific open question|one concrete sentence).*",
    re.I)
_LABELS = re.compile(r"\s*(?:\((?:[nMP]\d+(?:[,;\s]+|(?=\))))+\)|\[(?:[nMP]\d+[,;\s]*|unverified)+\])")      # (n4, n1), [M3]
_TO_THE_USER = re.compile(r"\byou(?:r|rs|rself)?\b", re.I)
_TASK = re.compile(r"^(?:address|analy[sz]e|assess|check|collect|compare|consider|decide|define|determine|ensure|establish|"
                   r"evaluate|examine|explore|find|focus|gather|identify|investigate|look|search|seek|sequence|use|verify)\b", re.I)
_QUESTION = re.compile(r"\?$|^(?:who|what|when|where|which|why|how|whether|is|are|was|were|do|does|did|can|could|should|will|"
                       r"would|has|have|to what)\b", re.I)
# An entry made only of these words names no subject: "Evidence Evaluation and Credibility".
_METHOD_WORDS = frozenset("""a an and the of for in on to with or by from more further next key main specific suitable rival alternative
    approach analysis argument arguments assess assessment address bias causal causation claims contradiction contradictions
    counterargument counterarguments counterclaim credibility criteria define definitions design development empirical
    evaluate evaluating evaluation evidence explanation explanations findings gathering identification identify identifying
    investigate investigating limits limitations literature mechanism method methodology methods ordering progression
    quantification quantify quantifying research response responses review scope search sequence sequencing source sources
    steps strategy structure structuring synthesis terms thesis topic topics verification writing""".split())
_NOT_AN_ANSWER = re.compile(r"^(?:<.*>|\[.*\]|n/?a|none|tbd|unknown|sub(?:topic)? ?[a-z0-9])$", re.I)


def load(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {"main_goal": str(raw)} if str(raw or "").strip() else {}
    return value if isinstance(value, dict) else {}


def is_template_text(value: Any) -> bool:
    return bool(_TEMPLATE.match(clean(value)))


def without_template_text(value: Any) -> Any:
    """The same value without copied instruction text; None when nothing real is left."""
    if isinstance(value, Mapping):
        kept = {key: without_template_text(item) if item not in ([], {}) else item
                for key, item in value.items() if not is_template_text(key)}
        kept = {key: item for key, item in kept.items() if item is not None}
        return kept or None
    if isinstance(value, list):
        kept = [item for item in map(without_template_text, value) if item is not None]
        return kept or None
    return None if isinstance(value, str) and is_template_text(value) else value


def cleaned(manifest: Mapping[str, Any]) -> Dict[str, Any]:
    """The manifest without copied instruction text; empty sections the user made are kept."""
    out = {}
    for key, value in manifest.items():
        kept = value if value in ("", [], {}, None) else without_template_text(value)
        if kept is not None and not is_template_text(key):
            out[key] = kept
    return out


def _items(value: Any) -> List[str]:
    if isinstance(value, Mapping):
        return [f"{key}: {'; '.join(_items(item))}".rstrip(": ") for key, item in value.items()]
    if isinstance(value, (list, tuple)):
        return [entry for item in value for entry in _items(item)]
    return [clean(value)] if clean(value) else []


def render(raw: Any) -> str:
    """The manifest as short lines; "" when it holds nothing."""
    lines = []
    for key, value in cleaned(load(raw)).items():
        items = _items(value)
        if not items:
            continue
        lines += [f"{key}: {items[0]}"] if isinstance(value, str) else [f"{key}:"] + [f"- {item}" for item in items]
    return "\n".join(lines)


def overview(titles: Iterable[str], focuses: Iterable[str], limit: int = 12, board: Iterable[str] = ()) -> str:
    """What the project holds, so an update fits the project and not only the last answer."""
    names, topics = ([cut(clean(value), 80) for value in values if clean(value)] for values in (titles, focuses))
    cards = list(dict.fromkeys(cut(clean(value), 140) for value in board if clean(value)))
    more = f"; and {len(names) - limit} more" if len(names) > limit else ""
    return "\n".join(filter(None, [f"Sources: {'; '.join(names[:limit])}{more}" if names else "",
                                   f"Research focuses: {'; '.join(topics[:limit])}" if topics else "",
                                   "\n".join(["Claims and questions on the user's board:", *(f"- {line}" for line in cards[:limit])])
                                   if cards else ""]))


def _unwrapped(text: str) -> str:
    """Without context labels, and without brackets the model put around the whole entry or its parts."""
    text = _LABELS.sub("", clean(text)).strip("*\"“” ")
    text = re.sub(r"^\(([^()]*)\)(?=\s*(?::|$))", r"\1", text)               # "(Topic): …" and "(all of it)"
    text = re.sub(r"(?<=[:;] )\(([^()]*)\)(?=\s*(?:;|$))", r"\1", text)      # "Topic: (part); (part)"
    if text.startswith("(") and text.count("(") > text.count(")"):
        text = text[1:]
    if text.endswith(")") and text.count(")") > text.count("("):
        text = text[:-1]
    return re.sub(r"\s+(?=[:;])", "", text).strip()


def is_method_advice(key: str, value: str) -> bool:
    """True for how to research or write instead of what the project is about."""
    if _TO_THE_USER.search(value):
        return True
    section = re.sub(r"[\W_]+", "", key.lower())
    if section in {"openquestions", "openquestion"} and not _QUESTION.search(value):
        return True
    if section in {"majortopics", "majortopic", "topics"} and _TASK.match(value):
        return True
    name = value.partition(":")[0] if section not in SINGLE else value
    return not set(re.findall(r"[^\W\d_]+", name.lower())) - _METHOD_WORDS


def _finished_lines(text: str, max_tokens: int) -> List[str]:
    """The lines, without a last one that was cut off by the answer limit."""
    lines = str(text or "").strip().splitlines()
    if not lines:
        return []
    last = lines[-1].rstrip()
    at_limit = max_tokens and estimate_tokens(text) >= max_tokens * 0.75 and not last.endswith((".", "?", "!"))
    return lines[:-1] if at_limit or last.count("(") > last.count(")") else lines


def parse_changes(text: str, max_tokens: int = 0) -> Tuple[str, List[Tuple[str, str, str]]]:
    """("update", changes), ("skipped", []) when nothing is about the project, or ("failed", []) when nothing usable
    was written. ``max_tokens`` is the answer limit the model had."""
    changes, refused, none = [], 0, False
    for line in _finished_lines(text, max_tokens):
        match = _CHANGE.match(line.strip())
        if not match:
            none = none or bool(_NONE.match(line.strip()))
            continue
        action, key, value = match.group(1).upper(), clean(match.group(2)).strip("*\"'() "), _unwrapped(match.group(3))
        if not value or _NOT_AN_ANSWER.match(value) or is_template_text(value) or is_template_text(key) \
                or value.lower() in EXAMPLE_TEXTS:
            refused += 1
            continue
        several = action == "ADD" and ":" not in value and ";" in value
        for part in value.split(";") if several else [value]:       # several entries on one line
            part = clean(part)
            if action != "REMOVE" and part and (len(part) > MAX_ITEM_CHARS or is_method_advice(key, part)):
                none = True                                         # understood, but not about the subject
            elif part:
                changes.append((action, key[:MAX_KEY_CHARS], part))
    if changes:
        return "update", changes[:MAX_CHANGES]
    return ("skipped", []) if none and not refused else ("failed", [])


def _existing_key(manifest: Mapping[str, Any], key: str) -> str:
    wanted = re.sub(r"[\W_]+", "", key.lower())
    for name in [*manifest, *SECTIONS]:
        if re.sub(r"[\W_]+", "", str(name).lower()) in {wanted, wanted + "s", wanted.rstrip("s")}:
            return name
    return key


def _add(value: Any, item: str) -> Tuple[Any, bool]:
    if isinstance(value, Mapping):                      # Major Topics: {topic: [subtopics]}
        name, _, rest = item.partition(":")
        key = next((k for k in value if str(k).lower() == name.strip().lower()), name.strip())
        old = value.get(key)
        subs = [str(s) for s in old] if isinstance(old, list) else ([str(old)] if old else [])
        new = [part.strip(" .") for part in rest.split(";") if part.strip(" .")]
        fresh = [part for part in new if part.lower() not in {s.lower() for s in subs}]
        return {**value, key: subs + fresh}, bool(fresh) or key not in value
    items = list(value) if isinstance(value, list) else ([value] if clean(value) else [])
    if item.lower() in {clean(old).lower() for old in items if isinstance(old, str)}:
        return value, False
    return items + [item], True


def _remove(value: Any, item: str) -> Tuple[Any, bool]:
    wanted = item.lower()
    if isinstance(value, Mapping):
        kept: Any = {k: v for k, v in value.items() if str(k).lower() != wanted}
    elif isinstance(value, list):
        kept = [old for old in value if clean(old).lower() != wanted]
    else:
        kept = "" if clean(value).lower() == wanted else value
    return kept, kept != value


def merge(raw: Any, changes: Iterable[Tuple[str, str, str]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(the new manifest, what changed per section for display). The second is empty when nothing changed."""
    manifest = cleaned(load(raw))
    shown: Dict[str, List[str]] = {}
    for action, written, value in changes:
        key = _existing_key(manifest, written)
        current = manifest.get(key)
        single = key.lower() in SINGLE or (isinstance(current, str) and bool(clean(current)))
        if action == "REMOVE":
            new, changed = _remove(current, value) if key in manifest else (current, False)
            text = f"Removed: {value}"
        elif action == "SET" and (single or current in (None, "")) and not isinstance(current, (list, Mapping)):
            new, changed, text = (value if single else [value]), clean(current).lower() != value.lower(), value
        elif key.lower() in SINGLE:                     # ADD to a one-sentence section replaces it
            new, changed, text = value, clean(current).lower() != value.lower(), value
        else:                                           # SET on a list never wipes the user's other entries
            (new, changed), text = _add(current, value), value
        if changed:
            manifest[key] = new
            shown.setdefault(key, []).append(text)
    return manifest, {key: (items[0] if len(items) == 1 else items) for key, items in shown.items()}
