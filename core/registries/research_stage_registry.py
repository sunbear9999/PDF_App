"""Research stages: what kind of methods help a question needs, and how to look it up.

Used by the methodology-grounded Brainstorm. The model plans the search; these definitions
name the allowed stages, supply searches when the plan is unusable or finds too little, and
say which words belong to research methods rather than to the user's subject. Plugins add
stages with ``api.methodology.register_stage``.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class ResearchStage:
    id: str
    label: str
    cues: str                         # regex (case-insensitive) looked for in the user's question
    searches: Tuple[str, ...]         # methods wording, most useful first; never subject matter
    plugin_id: str = ""


@dataclass(frozen=True)
class QuestionShape:
    """How the question is built ("would X lead to Y") implies design concerns whatever its subject."""
    id: str
    label: str
    cues: str
    searches: Tuple[str, ...]
    stages: Tuple[str, ...] = ()


STAGES = (
    ResearchStage("topic_exploration", "Topic exploration",
                  r"\b(brainstorm|ideas?|topics?|interested in|explor\w+|where (?:do|should) i (?:start|begin)|get(?:ting)? started)\b",
                  ("choosing and narrowing a research topic", "background reading before choosing a topic")),
    ResearchStage("research_question", "Research question development",
                  r"\bresearch questions?\b|\b(narrow|refine|focus|too broad|too narrow|scope|what (?:should|could) i ask)\b",
                  ("developing a research question", "characteristics of a good research question",
                   "narrowing a broad question")),
    ResearchStage("literature_discovery", "Literature discovery",
                  r"\b(find|search(?:ing)?|databases?|keywords?|google scholar|librar(?:y|ies)|where can i find)\b.*\b(sources?|articles?|studies|literature|papers?|evidence)?",
                  ("search strategy keywords and databases", "finding scholarly sources", "types of sources for research")),
    ResearchStage("literature_review", "Literature review",
                  r"\b(literature review|lit review|systematic review|scoping review|synthesi[sz]\w*|state of the (?:field|research)|gaps? in)\b",
                  ("synthesizing sources in a literature review", "types of literature review",
                   "identifying gaps in the literature")),
    ResearchStage("research_design", "Research design",
                  r"\b(design|method(?:s|ology)?|approach|qualitative|quantitative|mixed methods?|case stud(?:y|ies)|ethnograph\w+|experiment\w*|how (?:should|would|could|can|do) i (?:study|research|investigate|test|examine|measure))\b",
                  ("choosing a research design", "matching research design to the research question",
                   "case selection and comparison")),
    ResearchStage("hypothesis", "Hypothesis development",
                  r"\b(hypothes[ie]s\w*|predict\w*|propositions?|variables?|causal mechanism)\b",
                  ("developing a hypothesis or proposition", "variables and causal mechanism")),
    ResearchStage("evidence_evaluation", "Evidence evaluation",
                  r"\b(credib\w+|reliab\w+|trustworth\w+|bias(?:ed)?|quality of|evaluat\w+|fact|opinion|peer.review\w*)\b",
                  ("evaluating the credibility of sources", "evaluating evidence quality and bias",
                   "fact versus opinion in sources")),
    ResearchStage("data_collection", "Data collection",
                  r"\b(interview\w*|survey\w*|focus groups?|sampl\w+|participants?|observ(?:e|ation)\w*|questionnaires?|archiv\w+|collect\w* data|recruit\w*)\b",
                  ("choosing data collection techniques", "sampling strategy and sample size",
                   "designing interview questions")),
    ResearchStage("data_analysis", "Data analysis",
                  r"\b(analy[sz]\w+|cod(?:e|ing)|themes?|thematic|content analysis|statistic\w*|regression|patterns?)\b",
                  ("analyzing qualitative data and coding", "content analysis procedure", "identifying themes in data")),
    ResearchStage("argument", "Argument development",
                  r"\b(argu(?:e|ing|ment)\w*|thesis|claims?|persua\w+|defend|position)\b",
                  ("components of an academic argument", "supporting a claim with reasons and evidence",
                   "writing a thesis statement")),
    ResearchStage("counterargument", "Counterargument identification",
                  r"\b(counter.?arguments?|objections?|other side|critics?|oppos\w+|disagree\w*|rebut\w*|alternative explanations?)\b",
                  ("acknowledging and responding to counterarguments", "alternative explanations and rival interpretations")),
    ResearchStage("interpretation", "Interpretation of findings",
                  r"\b(interpret\w*|findings?|results?|mean(?:s|ing)?|conclu\w+|generali[sz]\w*|implications?)\b",
                  ("interpreting findings and drawing conclusions", "generalizability and transferability of findings")),
    ResearchStage("limitations", "Research limitations",
                  r"\b(limit(?:s|ation|ations)?|weakness\w*|validity|caveats?|shortcomings?|uncertaint\w+)\b",
                  ("limitations of a study", "validity and trustworthiness of research")),
    ResearchStage("writing", "Academic writing",
                  r"\b(writ(?:e|ing)|draft\w*|outline|introduction|paragraphs?|structure|cit(?:e|ing|ation)\w*|paper|essay|dissertation)\b",
                  ("structure of an academic paper", "writing clearly for an academic audience", "when to cite sources")),
    ResearchStage("ethics", "Research ethics and transparency",
                  r"\b(ethic\w*|consent|irb|confidential\w*|privacy|harm|transparen\w+|plagiari\w+|positionality|reflexiv\w+)\b",
                  ("research ethics and informed consent", "protecting participants and confidentiality",
                   "reflexivity and researcher positionality")),
)

SHAPES = (
    QuestionShape("causal", "asks about an effect or cause",
                  r"\b(effects?|affects?|impacts?|influences?|caus\w+|leads? to|result(?:s|ed)? in|benefits?|because of|drives?|why (?:do|does|did|are|is|has|have))\b",
                  ("alternative explanations for a finding", "comparison and case selection in research design",
                   "defining key concepts and how they will be observed"), ("research_design", "counterargument")),
    QuestionShape("counterfactual", "asks what would happen under other conditions",
                  r"\b(if .{3,120}\b(?:would|could|might|will)|would .{3,120}\bif|what if|counterfactual\w*|likely to|in the future|forecast\w*)\b",
                  ("using historical and comparative cases as evidence", "supporting a claim with reasons and evidence",
                   "acknowledging limits and uncertainty of conclusions"),
                  ("research_design", "evidence_evaluation", "limitations")),
    QuestionShape("comparative", "compares cases or groups",
                  r"\b(compar\w+|versus|vs\.?|differ\w*|than|between|relative to|across (?:countries|states|groups|cases))\b",
                  ("comparing cases or groups", "criteria for selecting cases to compare"), ("research_design",)),
    QuestionShape("normative", "asks what should be done",
                  r"\b(should|ought|justif\w+|(?:un)?ethical|right to|fair(?:ness)?|just(?:ice)?)\b",
                  ("components of an academic argument", "acknowledging and responding to counterarguments"),
                  ("argument", "counterargument")),
    QuestionShape("interpretive", "asks about meaning or interpretation",
                  r"\b(meanings?|interpret\w*|represent(?:s|ed|ation)\w*|portray\w*|doctrine|statut\w*|court|discourse|narratives?|experiences?|understand(?:s|ing)?|perceiv\w+|perceptions?)\b",
                  ("interpretive approaches to research", "analyzing texts and documents as data",
                   "choosing an approach or tradition for qualitative research"), ("research_design", "interpretation")),
)

# Words that belong to doing research. A planned search must contain at least one of these (or a
# word from the library's own headings); otherwise it is about the subject, not the method.
_EXTRA_METHOD_WORDS = """
abstract analysis approach archive argument assumption audience bias case causal causality cause citation claim code
coding cohort collection compare comparison comparative concept conclusion confound consent construct context control
counterargument counterfactual credibility criteria data database definition design discourse document documentary ethics
ethnography evaluate evaluation evidence experiment explanation explanatory finding framework gap generalize
generalizability grounded historical hypothesis indicator inference inquiry interpret interpretation interpretive
interview limitation literature longitudinal measure measurement mechanism method methodology narrative observation
operational operationalize outcome paradigm participant perspective phenomenology policy positionality primary procedure
process proposition purpose qualitative quantitative question rationale reasoning reflexivity reliability report research
review rigor rival sample sampling scholarly scholarship scope secondary select selection significance source statistical
statistics strategy study survey synthesis synthesize systematic technique theme theoretical theory thesis topic
transferability transparency triangulation trustworthiness uncertainty unit validity variable warrant writing
""".split()

# Everyday words in the searches above that say nothing about method on their own.
_NOT_METHOD_WORDS = """about before choosing clearly concepts developing development field finding good historical how
narrowing people observed other searching sources states they under using when will with""".split()


def stem(word: str) -> str:
    """A crude shared root, enough to match "comparing" with "comparison" and "sources" with "source"."""
    word = word.lower()
    for ending in ("ization", "isation", "ational", "ations", "ation", "ments", "ment", "ities", "ity", "ings", "ing",
                   "ively", "ive", "isons", "ison", "ical", "ies", "es", "ed", "al", "s", "y", "e"):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[:-len(ending)]
    return word


class ResearchStageRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stages: Dict[str, ResearchStage] = {stage.id: stage for stage in STAGES}
        self.shapes = SHAPES

    def register(self, stage: ResearchStage) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9_.]{1,63}", stage.id) or not stage.label or not stage.searches:
            raise ValueError("A research stage needs a lowercase id, a label and at least one search.")
        re.compile(stage.cues)
        with self._lock:
            existing = self._stages.get(stage.id)
            if existing is not None and existing.plugin_id != stage.plugin_id:
                raise ValueError(f"The research stage “{stage.id}” already exists.")
            self._stages[stage.id] = stage

    def remove_by_plugin(self, plugin_id: str) -> None:
        with self._lock:
            self._stages = {k: v for k, v in self._stages.items() if not plugin_id or v.plugin_id != plugin_id}

    def all(self) -> List[ResearchStage]:
        with self._lock:
            return list(self._stages.values())

    def get(self, stage_id: str):
        return self._stages.get(stage_id)

    def method_stems(self) -> set:
        """Stems of every methods word known to the registry."""
        words = set(_EXTRA_METHOD_WORDS)
        for item in [*self.all(), *self.shapes]:
            for search in item.searches:
                words.update(re.findall(r"[a-z]{4,}", search.lower()))
        return {stem(word) for word in words} - {stem(word) for word in _NOT_METHOD_WORDS}


_default = ResearchStageRegistry()


def default_registry() -> ResearchStageRegistry:
    return _default
