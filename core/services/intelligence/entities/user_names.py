"""Names the user declared as entities from a selection ("Save as entity").

Each declared name is found wherever a sentence writes it as a whole word: as
selected, in capitals (a heading), or with only its first letter's case changed
(the start of a sentence). Words may be split by any whitespace (line wraps).
The user's decision is authoritative: it keeps its span and type, skips the
name filters and usage typing, and overlapping automatic spans give way
(``abbreviation_names.merge``). The mentions are model-free human decisions.

A declaration may carry ``aliases`` (other wordings the user said mean the same
entity: "sickness" for "disease") and a ``target_key`` (the key of the existing
entity the aliases were added to). Every alias mention is grouped under that key,
so it joins the same canonical entity. Concept names (common nouns) also match a
plural ending: "disease" finds "diseases".
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List

from core.models.entity_categories import MEASURE_TYPES, TYPE_LABELS
from core.models.intelligence_models import EntityMention
from core.services.intelligence.entity_extractor import normalize_key

EXTRACTOR_ID = "user_entity"
CONFIDENCE = 1.0
MAX_NAME_CHARS = 160           # a selection longer than this is a passage, not a name
MIN_LETTERS = 2
MAX_ALIASES = 20
PLURAL_TYPES = frozenset({"CONCEPT"})
_PLURAL = r"(?:e?s)?"
# Types a person may give a name; values and measures belong to the Dates and Tables stages.
DECLARABLE_TYPES = tuple(kind for kind in TYPE_LABELS if kind not in MEASURE_TYPES)


def folded(text: str) -> str:
    return " ".join((text or "").casefold().split())


def clean_name(text: str) -> str:
    """The selection as a name: whitespace collapsed, surrounding punctuation dropped."""
    return " ".join((text or "").split()).strip(" \t.,;:!?\"'“”‘’()[]{}")


def name_problem(name: str, entity_type: str) -> str:
    """Why ``name`` cannot be declared as ``entity_type`` (empty when it can)."""
    if entity_type not in DECLARABLE_TYPES:
        return "Choose a name type (person, organisation, place, …)."
    if sum(c.isalpha() for c in name) < MIN_LETTERS:
        return "A name needs at least two letters."
    if len(name) > MAX_NAME_CHARS:
        return f"Select a name of at most {MAX_NAME_CHARS} characters, not a passage."
    return ""


def digest(rows: List[Dict[str, Any]]) -> str:
    """Identity of a set of declared names, for the Entities stage fingerprint."""
    table = sorted(_identity(row) for row in rows)
    return hashlib.sha256(repr(table).encode("utf-8", "replace")).hexdigest() if table else ""


def _identity(row: Dict[str, Any]):
    meta, kind = row.get("metadata") or {}, row.get("entity_type") or ""
    base = (row["rule_id"], kind, meta.get("surface") or "")
    extra = tuple(sorted(aliases_of(row))) + ((meta.get("target_key") or "",) if meta.get("target_key") else ())
    if kind in PLURAL_TYPES:
        extra += ("plural",)
    return base + (extra,) if extra else base       # declarations without extras keep their old identity


def aliases_of(row: Dict[str, Any]) -> List[str]:
    aliases = [clean_name(a) for a in (row.get("metadata") or {}).get("aliases") or []]
    return [a for a in dict.fromkeys(aliases) if a][:MAX_ALIASES]


def scoped(rows: List[Dict[str, Any]], source_id: str) -> List[Dict[str, Any]]:
    """Declared names known to occur in ``source_id`` (recorded when the name was declared)."""
    return [row for row in rows if source_id in ((row.get("metadata") or {}).get("source_ids") or [])]


class UserNameExtractor:
    """Finds the declared names in each sentence (built per run from the rules)."""
    id = EXTRACTOR_ID
    layer = 0

    def __init__(self, rows: List[Dict[str, Any]]) -> None:
        self.names = []
        for row in rows:
            meta = row.get("metadata") or {}
            surface = clean_name(meta.get("surface") or "")
            kind = row.get("entity_type") or ""
            if not surface or name_problem(surface, kind):
                continue
            key = meta.get("target_key") or normalize_key(surface, kind)
            for written in [surface, *aliases_of(row)]:
                if not name_problem(written, kind):
                    self.names.append((written, kind, row["rule_id"], _pattern(written, kind), key, surface))
        self.names.sort(key=lambda item: -len(item[0]))         # "Crow Tribe" before "Crow"
        self.entity_types = sorted({item[1] for item in self.names})

    def extract(self, text: str, context: Any = None) -> List[EntityMention]:
        found, taken = [], []
        for written, kind, rule_id, pattern, key, surface in self.names:
            for match in pattern.finditer(text):
                if not _same_name(match.group("name"), written):
                    continue
                if any(match.start() < end and start < match.end() for start, end in taken):
                    continue
                taken.append((match.start(), match.end()))
                reason = {"rule": "user_entity", "surfaces": [surface]}
                if written != surface:
                    reason["alias"] = written
                found.append(EntityMention(
                    match.group(), kind, char_start=match.start(), char_end=match.end(),
                    normalized_key=key, extractor_id=EXTRACTOR_ID, confidence=CONFIDENCE,
                    metadata={"authoritative": True, "user_declared": True, "user_rule_id": rule_id,
                              "method": "user_declared", "reason": reason}))
        return found


def _pattern(written: str, kind: str):
    words = [re.escape(word) for word in written.split()]
    ending = _PLURAL if kind in PLURAL_TYPES else ""
    return re.compile(r"(?<![\w])(?P<name>" + r"\s+".join(words) + ")" + ending + r"(?![\w])", re.IGNORECASE)


def _same_name(written: str, surface: str) -> bool:
    """As declared, all in capitals, or differing only in the first letter's case."""
    written = " ".join(written.split())
    if written == surface or (written.isupper() and written.casefold() == surface.casefold()):
        return True
    return written[1:] == surface[1:] and written[:1].casefold() == surface[:1].casefold()
