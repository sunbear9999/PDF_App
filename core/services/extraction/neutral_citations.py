"""Neutral (medium-neutral) case citations and numbered paragraphs in judgments.

Courts in the UK, the Commonwealth and many online jurisdictions cite decisions by year,
court and number instead of a printed reporter: "[2019] UKSC 5", "2019 SCC 12",
"[2020] EWCA Civ 214", "2026 SDSC 12". The court abbreviation is open-ended, so a bare
"2020 COVID 19" must not count: a bracketed year is enough on its own; a bare year needs a
case-name cue just before it ("X v Y", "In re", "Ex parte", "Ref re") or a court the same
document already cites that way.

Judgments also number their paragraphs "[1]", "[2]", … at the start of each paragraph.
Those labels are not citations of a numbered reference list.
"""
from __future__ import annotations

import re
from typing import Iterable, List, NamedTuple, Optional, Pattern, Set

_YEAR = r"(?:1[89]|20)\d{2}"
_DIVISION = r"(?:\s+(?:Civ|Crim|Admin|Fam|Comm|Ch|QB|KB|Pat|TCC|IPEC))?"
NEUTRAL_RE = re.compile(
    r"(?<![\w\[])(?:\[(?P<byear>" + _YEAR + r")\]|(?P<year>" + _YEAR + r"))\s+"
    r"(?P<court>[A-Z][A-Za-z]{0,7}" + _DIVISION + r")\s+(?P<number>\d{1,5})(?![\d%]|[.,]\d|\w)"
)
# Words that follow a year without naming a court ("1990 June 4", "2024 Act 3"). Both cue lists are
# pattern packs (``CUE_PACK``, ``NOT_COURT_PACK``) a plugin can replace for its jurisdiction.
NOT_COURT = r"(?i)^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|july|august|september|october|november|december|the|in|at|on|and|of|for|to|no|vol|page|para|part|art|article|articles|act|chapter|section|table|figure|note|edition|ed)$"
NOT_COURT_RE = re.compile(NOT_COURT)
CASE_CUE_PATTERN = r"(?:\bv\.?\s|\bvs\.?\s|\b[Ii]n\s+re\b|\bRe\s|\bRef(?:erence)?\s+re\b|\b[Ee]x\s+parte\b)"
CASE_CUE = re.compile(CASE_CUE_PATTERN)
CUE_PACK, NOT_COURT_PACK = "neutral_citation_case_cue", "neutral_citation_not_court"
CUE_WINDOW = 160            # characters before a bare-year citation that may hold its case name
CAPTION_BLOCKS = 8          # a judgment states its own citation within its first blocks

PARAGRAPH_LABEL_RE = re.compile(r"\s*(\[(\d{1,4})\])(?=\s|$)")
MIN_PARAGRAPH_LABELS = 3
PARAGRAPH_SEQUENCE_SHARE = 0.8   # share of labels that continue the count (n+1) or restart it (1)


class NeutralCitation(NamedTuple):
    start: int
    end: int
    key: str
    court: str
    bracketed: bool


def court_key(court: str) -> str:
    return re.sub(r"[^a-z0-9]", "", court.casefold())


def neutral_key(match) -> str:
    year = match["byear"] or match["year"]
    return f"neutral|{year}|{court_key(match['court'])}|{int(match['number'])}"


class Cues(NamedTuple):
    case: Pattern = CASE_CUE
    not_court: Pattern = NOT_COURT_RE


def cues_from(registry) -> Cues:
    """The registered packs, else the defaults above."""
    def first(pack_id, default):
        pack = registry.get_pack(pack_id) if registry else None
        return pack.compiled[0] if pack and pack.compiled else default
    return Cues(first(CUE_PACK, CASE_CUE), first(NOT_COURT_PACK, NOT_COURT_RE))


def _candidates(text: str, cues: Cues = Cues()):
    for match in NEUTRAL_RE.finditer(text or ""):
        if not cues.not_court.match(match["court"].split()[0]):
            yield match


def known_courts(texts: Iterable[str], cues: Cues = Cues()) -> Set[str]:
    """Courts a document cites unambiguously (bracketed year or a case name before it)."""
    courts: Set[str] = set()
    for text in texts:
        for match in _candidates(text, cues):
            if match["byear"] or cues.case.search(text[max(0, match.start() - CUE_WINDOW):match.start()]):
                courts.add(court_key(match["court"]))
    return courts


def neutral_citations(text: str, courts: Optional[Set[str]] = None, cues: Cues = Cues()) -> List[NeutralCitation]:
    found = []
    for match in _candidates(text, cues):
        court = court_key(match["court"])
        bracketed = bool(match["byear"])
        cued = cues.case.search(text[max(0, match.start() - CUE_WINDOW):match.start()])
        if bracketed or cued or court in (courts or set()):
            found.append(NeutralCitation(match.start(), match.end(), neutral_key(match), court, bracketed))
    return found


def authority_key(text: str) -> str:
    """Key of a neutral citation's raw text ("[2025] SDSC 9" → "neutral|2025|sdsc|9")."""
    for match in _candidates(text):
        return neutral_key(match)
    return ""


def paragraph_label_spans(blocks) -> Set[tuple]:
    """(block_id, start, end) of "[n]" labels opening paragraphs, when the document numbers its
    paragraphs: enough of them, counting up and restarting at 1 for each separate opinion."""
    labels = []
    for block in blocks:
        match = PARAGRAPH_LABEL_RE.match(block.exact_text or "")
        if match:
            labels.append(((block.block_id, match.start(1), match.end(1)), int(match.group(2))))
    if len(labels) < MIN_PARAGRAPH_LABELS:
        return set()
    steps = [current == previous + 1 or current == 1
             for (_, previous), (_, current) in zip(labels, labels[1:])]
    if sum(steps) < PARAGRAPH_SEQUENCE_SHARE * len(steps):
        return set()
    return {span for span, _ in labels}


def self_citation_key(title: str, first_page_keys: List[str]) -> str:
    """The citation a judgment gives itself: the one in its title, else the first in its caption."""
    own = authority_key(title or "")
    if own:
        return own
    return first_page_keys[0] if first_page_keys else ""
