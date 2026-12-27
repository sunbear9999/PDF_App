"""Offline search over help topics: every word of the question, synonyms, small typing mistakes."""
from __future__ import annotations

import json
import os
import re
import unicodedata
from functools import lru_cache
from typing import Dict, Iterable, List, Set, Tuple

from core.help.models import HelpTopic

SYNONYMS_FILE = os.path.join(os.path.dirname(__file__), "content", "synonyms.json")
WEIGHTS = {"title": 12, "keywords": 9, "subcategory": 4, "summary": 4, "body": 1}
STOP_WORDS = frozenset("a an and are as at be but by can do does for from get has have how i if in into is it its me my "
                       "of on or papyrus should so that the then there this to use using want was what when where "
                       "which why will with you your".split())
MIN_FUZZY = 5                       # shorter words have too many neighbours
SYNONYM_SHARE, PREFIX_SHARE, FUZZY_SHARE = .7, .6, .5
MISSING_WORD_SHARE = .35            # a page without one of the words sinks, but stays findable

Fields = Dict[str, Set[str]]


def words(text: str) -> List[str]:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return [_stem(word) for word in re.findall(r"[a-z0-9]+", plain)]


def _stem(word: str) -> str:
    """Enough for plurals and -ing: "highlights", "highlighting" and "highlight" meet."""
    for ending, keep in (("ing", 5), ("ies", 3), ("es", 5), ("ed", 5), ("s", 3)):
        if word.endswith(ending) and len(word) - len(ending) >= keep - 1 and not word.endswith("ss"):
            return word[:-len(ending)] + ("y" if ending == "ies" else "")
    return word


@lru_cache(maxsize=1)
def synonyms() -> Dict[str, Tuple[str, ...]]:
    """Any phrase of a group stands for the others. A missing file only costs synonyms."""
    try:
        with open(SYNONYMS_FILE, encoding="utf-8") as handle:
            groups = json.load(handle)
    except (OSError, ValueError):
        return {}
    table: Dict[str, Tuple[str, ...]] = {}
    for group in groups:
        for phrase in group:
            others = tuple(other for other in group if other != phrase)
            key = " ".join(words(phrase))
            table[key] = table.get(key, ()) + others
    return table


def one_edit_apart(first: str, second: str) -> bool:
    """One letter added, left out, changed, or two neighbours swapped."""
    if abs(len(first) - len(second)) > 1 or first == second:
        return first == second
    start = 0
    while start < min(len(first), len(second)) and first[start] == second[start]:
        start += 1
    a, b = first[start:], second[start:]
    return a[1:] == b or a == b[1:] or a[1:] == b[1:] or (a[:2] == b[:2][::-1] and a[2:] == b[2:])


class SearchIndex:
    def __init__(self) -> None:
        self._fields: Dict[str, Fields] = {}

    def forget(self, topic_id: str) -> None:
        self._fields.pop(topic_id, None)

    def search(self, query: str, topics: Iterable[HelpTopic], limit: int) -> List[HelpTopic]:
        wanted = words(query)
        useful = [word for word in wanted if word not in STOP_WORDS] or wanted
        if not useful:
            return []
        extra = self._related(wanted)
        scored = []
        for topic in topics:
            score = self._score(topic, useful, extra)
            if score:
                scored.append((score * (1 if topic.level == "beginner" else .85), topic))
        scored.sort(key=lambda pair: (-pair[0], pair[1].title))
        return [topic for _, topic in scored[:limit]]

    @staticmethod
    def _related(wanted: List[str]) -> List[List[str]]:
        """Phrases that mean the same as part of the question."""
        table, found = synonyms(), []
        for size in range(1, 4):
            for start in range(len(wanted) - size + 1):
                for phrase in table.get(" ".join(wanted[start:start + size]), ()):
                    found.append([word for word in words(phrase) if word not in STOP_WORDS])
        return found

    def _score(self, topic: HelpTopic, useful: List[str], extra: List[List[str]]) -> float:
        fields = self._fields.get(topic.id)
        if fields is None:
            fields = self._fields[topic.id] = self._read(topic)
        points = [self._word(word, fields) for word in useful]
        direct = sum(points) * MISSING_WORD_SHARE ** (sum(not p for p in points) / len(points) * 2)
        related = [min((self._word(word, fields) for word in phrase), default=0) for phrase in extra]
        return direct + SYNONYM_SHARE * max(related, default=0)

    @staticmethod
    def _read(topic: HelpTopic) -> Fields:
        return {"title": set(words(topic.title)),
                "keywords": set(words(" ".join([*topic.keywords, *topic.synonyms]))),
                "subcategory": set(words(topic.subcategory)), "summary": set(words(topic.summary)),
                "body": set(words(topic.body))}

    @staticmethod
    def _word(word: str, fields: Fields) -> float:
        total = 0.0
        for name, weight in WEIGHTS.items():
            present = fields[name]
            if word in present:
                total += weight
            elif len(word) >= 3 and any(other.startswith(word) for other in present):
                total += weight * PREFIX_SHARE
            elif len(word) >= MIN_FUZZY and name != "body" and any(one_edit_apart(word, o) for o in present):
                total += weight * FUZZY_SHARE
        return total
