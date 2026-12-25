"""From the model's plan (untrusted JSON) to a small, validated list of methods searches.

The plan says what kind of research help is needed. Searches must be about method, not the
user's subject: subject words (names and acronyms in the question that no methods document
uses) are removed, and a search with no methods word left is dropped. When the plan is
missing, malformed or leaves too little, the research-stage registry fills in, so retrieval
never depends on a well-behaved model.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional

from core.registries.research_stage_registry import ResearchStageRegistry, default_registry, stem
from core.utils.json_utils import extract_and_heal_json

MAX_SEARCHES, MIN_SEARCHES = 5, 3
MAX_STAGES = 4
MAX_SEARCH_WORDS = 12
MAX_TASK_CHARS = 220
SMALL_TALK_WORDS = 4
_WORD = re.compile(r"[^\W_][\w'’-]*")
_STOP = set("""a an and are as at be been but by can could did do does for from had has have how i if in into is it its
may me might my no not of on or our should so than that the their them then there these they this those to too us was we
were what when where which while who whom why will with would you your about after also before between during more most
other over some such through under very via versus""".split())
_ORDINARY = re.compile(r"^\W*(hi|hello|hey|thanks?(?: you)?|thank you|ok(?:ay)?|yes|no|great|cool|good (?:morning|evening|afternoon))\b", re.I)


@dataclass
class ResearchPlan:
    needed: bool = True
    task: str = ""                            # one sentence shown to the user
    stages: List[str] = field(default_factory=list)
    stage_labels: List[str] = field(default_factory=list)
    searches: List[str] = field(default_factory=list)
    planned_by: str = "model"                 # "model", "model+rules" (repaired) or "rules" (fallback)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def plan_schema(registry: Optional[ResearchStageRegistry] = None) -> Dict[str, Any]:
    ids = "|".join(stage.id for stage in (registry or default_registry()).all())
    return {"needs_methodology": True, "task": "one sentence: the kind of research help this question needs",
            "stages": [ids], "searches": ["3 to 5 short phrases about research method"]}


def build_plan(raw: Any, question: str, library_words: Iterable[str] = (),
               registry: Optional[ResearchStageRegistry] = None) -> ResearchPlan:
    registry = registry or default_registry()
    parsed = _parse(raw)
    if parsed is None:
        return _fallback(question, registry)
    if parsed.get("needs_methodology") is False and not _rule_stages(question, registry):
        return ResearchPlan(needed=False, task=_sentence(parsed.get("task")))
    stages = _stage_ids(parsed.get("stages"), registry)
    allowed = registry.method_stems() | {stem(w.lower()) for w in library_words}
    searches = _dedupe(filter(None, (_method_search(s, question, allowed) for s in _strings(parsed.get("searches")))))
    planned_by = "model"
    if len(searches) < MIN_SEARCHES or not stages:
        rules = _fallback(question, registry)
        stages = stages or rules.stages
        extra = [s for stage in stages for s in registry.get(stage).searches[:1]] + rules.searches
        searches = _dedupe([*searches, *extra])[:max(MIN_SEARCHES, len(searches))]
        planned_by = "model+rules"
    stages = stages[:MAX_STAGES]
    return ResearchPlan(True, _sentence(parsed.get("task")) or _describe(stages, registry), stages,
                        [registry.get(s).label for s in stages], searches[:MAX_SEARCHES], planned_by)


def broader_searches(plan: ResearchPlan, registry: Optional[ResearchStageRegistry] = None, limit: int = 3) -> List[str]:
    """Searches for the single second pass, when some planned ones found nothing."""
    registry = registry or default_registry()
    pool = [s for stage in plan.stages if registry.get(stage) for s in registry.get(stage).searches]
    used = {s.casefold() for s in plan.searches}
    return _dedupe(s for s in pool if s.casefold() not in used)[:limit]


# ---------------------------------------------------------------- the model's plan
def _parse(raw: Any) -> Optional[Dict[str, Any]]:
    if isinstance(raw, str):
        if not raw.strip():
            return None
        try:
            ok, raw = extract_and_heal_json(raw)
        except Exception:
            return None
        if not ok:
            return None
    if isinstance(raw, dict) and isinstance(raw.get("final_output"), dict):
        raw = raw["final_output"]
    return raw if isinstance(raw, dict) and ({"searches", "stages", "needs_methodology"} & set(raw)) else None


def _strings(value: Any) -> List[str]:
    if isinstance(value, str):
        value = re.split(r"[\n;|]", value)
    return [" ".join(v.split())[:200] for v in value if isinstance(v, str) and v.strip()][:12] \
        if isinstance(value, list) else []


def _stage_ids(value: Any, registry: ResearchStageRegistry) -> List[str]:
    known = {}
    for stage in registry.all():
        known[stage.id] = known[stage.label.casefold()] = stage.id
    found = []
    for item in _strings(value):
        for part in re.split(r"[|,]", item):
            key = part.strip().casefold()
            stage = known.get(key) or known.get(key.replace(" ", "_").replace("-", "_"))
            if stage and stage not in found:
                found.append(stage)
    return found if len(found) < len(registry.all()) else []      # echoing the whole list back is not a choice


def _method_search(search: str, question: str, allowed: set) -> str:
    """The search without the question's subject words, or "" when nothing about method remains."""
    subject = {w for w in subject_words(question) if stem(w) not in allowed}
    kept = [w for w in _WORD.findall(search) if w.casefold() not in subject][:MAX_SEARCH_WORDS]
    while kept and kept[-1].casefold() in _STOP:
        kept.pop()
    while kept and kept[0].casefold() in _STOP - {"how", "when", "what"}:
        kept.pop(0)
    content = [w for w in kept if w.casefold() not in _STOP]
    if len(content) < 2 or not any(stem(w) in allowed for w in content):
        return ""
    return " ".join(kept)


def subject_words(question: str) -> set:
    """Every content word of the question; the caller keeps the ones that are also methods words."""
    return {w.casefold() for w in _WORD.findall(question or "") if w.casefold() not in _STOP}


# ------------------------------------------------------------------ rules only
def _rule_stages(question: str, registry: ResearchStageRegistry) -> List[str]:
    if _ORDINARY.match(question or "") and len(_WORD.findall(question)) <= SMALL_TALK_WORDS:
        return []
    found = [stage.id for stage in registry.all() if re.search(stage.cues, question or "", re.I)]
    for shape in registry.shapes:
        if re.search(shape.cues, question or "", re.I | re.S):
            found += [s for s in shape.stages if s not in found and registry.get(s)]
    return found


def _fallback(question: str, registry: ResearchStageRegistry) -> ResearchPlan:
    shapes = [s for s in registry.shapes if re.search(s.cues, question or "", re.I | re.S)]
    named = [s for s in registry.all() if re.search(s.cues, question or "", re.I)]
    words = _WORD.findall(question or "")
    if not shapes and not named:
        if len(words) <= SMALL_TALK_WORDS or _ORDINARY.match(question or ""):
            return ResearchPlan(needed=False, planned_by="rules")
        named = [registry.get("research_question"), registry.get("topic_exploration")]
    stages = _dedupe([*(s.id for s in named), *(x for s in shapes for x in s.stages if registry.get(x))])[:MAX_STAGES]
    # One search from each match in turn, so a causal question about interviews gets both.
    groups = [list(item.searches) for item in [*shapes, *named]]
    searches = _dedupe(g[i] for i in range(max(map(len, groups))) for g in groups if i < len(g))[:MAX_SEARCHES]
    return ResearchPlan(True, _describe(stages, registry), stages, [registry.get(s).label for s in stages], searches,
                        "rules")


def _describe(stages: List[str], registry: ResearchStageRegistry) -> str:
    labels = [registry.get(s).label.lower() for s in stages]
    return f"Guidance on {', '.join(labels)}." if labels else "Guidance on developing the question into research."


def _sentence(value: Any) -> str:
    text = " ".join(str(value or "").split()) if isinstance(value, str) else ""
    return text if len(text) <= MAX_TASK_CHARS else text[:MAX_TASK_CHARS].rsplit(" ", 1)[0] + "…"


def _dedupe(values: Iterable[str]) -> List[str]:
    seen, out = set(), []
    for value in values:
        key = " ".join(sorted(stem(w) for w in _WORD.findall(value) if w.casefold() not in _STOP)) or value
        if key not in seen:
            seen.add(key)
            out.append(value)
    return out
