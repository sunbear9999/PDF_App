"""Papyrus's own requirements and features (the capability matrix).

A missing *requirement* disables a control. A missing *improvement* never does: the feature runs
without it and says what would make it better. Installing Ollama for search by meaning does not
install a chat model, and none is needed for it.
"""
from __future__ import annotations

from typing import Callable, List, Optional

from core.models.capability_models import (
    INSTALLING, MODEL_MISSING, NOT_INSTALLED, NOT_RUNNING, SWITCHED_OFF, WRONG_MODEL,
    CapabilitySpec, Missing, ModelFact, RequirementSpec, RequirementState, SetupFacts,
)
from core.registries import local_features
from core.registries import release_availability as release
from core.registries.capability_registry import DEPENDENCY_PREFIX, CapabilityRegistry

CHAT, EMBEDDING, VISION = "chat_model", "embedding_model", "vision_model"
SPEECH, WHISPER, FFMPEG, LIBREOFFICE = "read_aloud_voice", "speech_to_text_model", "ffmpeg", "libreoffice"
OCR = DEPENDENCY_PREFIX + "tesseract_ocr"
RERANKER, NLI = DEPENDENCY_PREFIX + "cross_encoder", DEPENDENCY_PREFIX + "nli_relation"
GLINER, GAZETTEER = DEPENDENCY_PREFIX + "gliner_multi", DEPENDENCY_PREFIX + "geonames_gazetteer"
LANGUAGE_ID, SPACY = DEPENDENCY_PREFIX + "language_id", DEPENDENCY_PREFIX + "spacy_md"

_TAG = {CHAT: "chat", EMBEDDING: "embedding", VISION: "vision"}
_ROLE = {CHAT: "main_answer_model", EMBEDDING: "embedding_model", VISION: "vision_model"}
_KIND = {CHAT: "a chat model", EMBEDDING: "an embedding model", VISION: "a model that can read images"}
WORDS_ONLY = "Without it, only exact words are matched."


def register_builtin_capabilities(registry: CapabilityRegistry, stages=None) -> None:
    for requirement in _requirements():
        registry.register_requirement(requirement)
    for capability in _capabilities():
        registry.register(capability)
    for spec in stages.all() if stages is not None else []:
        registry.register(stage_capability(spec))


# ------------------------------------------------------------- requirements

def _requirements() -> List[RequirementSpec]:
    return [
        RequirementSpec(CHAT, "A chat model", lambda facts: _language_model(CHAT, facts)),
        RequirementSpec(EMBEDDING, "An embedding model", lambda facts: _language_model(EMBEDDING, facts)),
        RequirementSpec(VISION, "A model that can read images", lambda facts: _language_model(VISION, facts)),
        RequirementSpec(SPEECH, "A reading voice", _speech),
        RequirementSpec(WHISPER, "Speech to text", _whisper),
        RequirementSpec(FFMPEG, "FFmpeg", _program("ffmpeg", "FFmpeg", "a free program from ffmpeg.org")),
        RequirementSpec(LIBREOFFICE, "LibreOffice",
                        _program("soffice", "LibreOffice", "a free program from libreoffice.org")),
    ]


def _language_model(kind: str, facts: SetupFacts) -> RequirementState:
    """A backend (any of them) and, on it, a model of the right kind."""
    label = {CHAT: "A chat model", EMBEDDING: "An embedding model", VISION: "A model that can read images"}[kind]
    present = any(facts.backends.values())
    model = model_for(kind, facts)
    chosen = facts.chosen.get(_ROLE[kind], "")
    state = dict(id=kind, label=label, installed=present and model is not None,
                 configured=model is not None and (kind != CHAT or not chosen or _same(chosen, model.id)),
                 enabled=not facts.switched_off, running=facts.running and model is not None)
    model_id, model_name = facts.suggested.get(_TAG[kind], ("", ""))
    model_text = _model_words(kind, facts, model_name)
    model_target = f"model:{model_id}"
    missing = []
    if facts.switched_off:
        missing.append(Missing(SWITCHED_OFF, "AI to be switched on in AI Setup", "ai_toggle"))
    elif not present:
        missing.append(_or_installing(facts, "backend:", Missing(
            NOT_INSTALLED, f"{_first_backend(facts)} (free, runs on this computer)", "backend:ollama",
            "core.llm.overview")))
        missing.append(Missing(NOT_INSTALLED, model_text, model_target))
    elif not facts.running:
        name = facts.backend_names.get(facts.backend_id, "the model program")
        missing.append(Missing(NOT_RUNNING, f"{name} to be running. It is installed, but does not answer",
                               f"backend:{facts.backend_id}", "core.llm.overview"))
    elif model is None:
        others = kind == VISION and any("chat" in item.tags for item in facts.models)
        missing.append(_or_installing(facts, f"model:{facts.backend_id}:{model_id}", Missing(
            WRONG_MODEL if others else MODEL_MISSING, model_text, model_target)))
    return RequirementState(missing=tuple(missing), detail=_by_name(kind, facts, model), **state)


def _model_words(kind: str, facts: SetupFacts, name: str) -> str:
    """Ollama embeds with one fixed model, so that one is named; elsewhere a model is an example."""
    if not name:
        return _KIND[kind]
    fixed = kind == EMBEDDING and (facts.backend_id or "ollama") == "ollama"
    return f"the embedding model {name}" if fixed else f"{_KIND[kind]} such as {name}"


def _by_name(kind: str, facts: SetupFacts, model: Optional[ModelFact]) -> str:
    """The program and the model: the ones in use, or the ones to install. Sizes only matter for a download."""
    program = facts.backend_names.get(facts.backend_id) or _first_backend(facts)
    model_id, model_name = facts.suggested.get(_TAG[kind], ("", ""))
    model_name = model_name.rsplit(" (", 1)[0]
    if model is None:
        return f"{program} with {_model_words(kind, facts, model_name)}"
    name = model_name if model_name and _same(model.id, model_id) else model.id.removesuffix(":latest")
    return f"{program} with the {_KIND[kind].split(' ', 1)[1]} {name}"


def model_for(kind: str, facts: SetupFacts) -> Optional[ModelFact]:
    """The installed model that would be used, or None."""
    fitting = [model for model in facts.models if _TAG[kind] in model.tags]
    if kind == EMBEDDING:
        # Vectors of different models cannot be mixed, so only the one in use counts.
        return next((model for model in fitting
                     if not facts.embedding_model or _same(model.id, facts.embedding_model)), None)
    chosen = facts.chosen.get(_ROLE[kind], "")
    return next((model for model in fitting if _same(model.id, chosen)), fitting[0] if fitting else None)


def _same(one: str, other: str) -> bool:
    return bool(one) and one.removesuffix(":latest") == other.removesuffix(":latest")


def _first_backend(facts: SetupFacts) -> str:
    return facts.backend_names.get("ollama") or next(iter(facts.backend_names.values()), "Ollama")


def _or_installing(facts: SetupFacts, prefix: str, missing: Missing) -> Missing:
    if any(key.startswith(prefix) for key in facts.installing):
        return Missing(INSTALLING, f"{missing.text}, which is being installed now", missing.target, missing.help_topic)
    return missing


def _speech(facts: SetupFacts) -> RequirementState:
    missing = []
    if not facts.piper:
        missing.append(_or_installing(facts, "program:piper", Missing(
            NOT_INSTALLED, "Piper, a small program that reads aloud", "program:piper", "core.tts.overview")))
    if not facts.voices:
        missing.append(_or_installing(facts, "voice:", Missing(NOT_INSTALLED, "a voice", "voice:")))
    return RequirementState(SPEECH, "A reading voice", facts.piper, facts.voices > 0, missing=tuple(missing))


def _whisper(facts: SetupFacts) -> RequirementState:
    if "whisper_cache" in facts.programs:           # a copy another program downloaded
        return RequirementState(WHISPER, "Speech to text", True, True)
    state = _dependency("whisper_small", facts)
    return RequirementState(WHISPER, "Speech to text", state.installed, state.configured, missing=state.missing)


def _program(name: str, label: str, about: str) -> Callable[[SetupFacts], RequirementState]:
    def check(facts: SetupFacts) -> RequirementState:
        found = name in facts.programs
        missing = () if found else (Missing(NOT_INSTALLED, f"{label}, {about}"),)
        return RequirementState(label.lower(), label, found, found, missing=missing)
    return check


def dependency_requirement(dep_id: str) -> RequirementSpec:
    return RequirementSpec(DEPENDENCY_PREFIX + dep_id, dep_id, lambda facts: _dependency(dep_id, facts))


def _dependency(dep_id: str, facts: SetupFacts) -> RequirementState:
    key = DEPENDENCY_PREFIX + dep_id
    label = facts.dependency_labels.get(dep_id, dep_id)
    ready = facts.dependencies.get(dep_id) == "ready"
    setting = facts.dependency_settings.get(dep_id, "")
    enabled = not setting or setting in facts.enabled_settings
    missing = ()
    if not ready:
        missing = (_or_installing(facts, key, Missing(NOT_INSTALLED, label, key)),)
    elif not enabled:
        missing = (Missing(SWITCHED_OFF, f"{label} to be switched on for this project", key),)
    return RequirementState(key, label, ready, ready, enabled, missing=missing)


# ------------------------------------------------------------- features

def _capabilities() -> List[CapabilitySpec]:
    def ai(key, label, *improves, feature="", topic="", fallback=""):
        return CapabilitySpec("ai." + key, label, (CHAT,), improves, fallback, feature, topic)
    sources = (EMBEDDING,)
    return [
        ai("chat", "Chat", *sources, topic="core.chat.overview", fallback=WORDS_ONLY),
        ai("brainstorm", "Brainstorm", *sources, fallback=WORDS_ONLY),
        ai("search_terms", "Suggesting search terms"),
        ai("workspace_tools", "This AI tool", feature=release.BOARD_AI),
        ai("selection_tools", "This AI tool"),
        *local_features.call("capabilities", ai, default=()),
        CapabilitySpec("ai.image_questions", "Asking about an image", (VISION,)),
        CapabilitySpec("search.meaning", "Search by meaning", (EMBEDDING,), (RERANKER,),
                       help_topic="core.search.overview"),
        CapabilitySpec("search.words", "Search", (), (EMBEDDING, RERANKER), WORDS_ONLY),
        CapabilitySpec("evidence.find", "Find Evidence", (), (EMBEDDING, RERANKER, NLI), WORDS_ONLY),
        CapabilitySpec("methodology.meaning", "Search by meaning in the methods books", (EMBEDDING,)),
        CapabilitySpec("source.ocr", "Reading text from images", (OCR,)),
        CapabilitySpec("source.transcription", "Transcription", (WHISPER,)),
        CapabilitySpec("source.legacy_doc", "Opening old .doc files", (LIBREOFFICE,)),
        CapabilitySpec("media.burn_captions", "Writing captions into a video", (FFMPEG,)),
        CapabilitySpec("reading.aloud", "Reading aloud", (SPEECH,), help_topic="core.tts.overview"),
    ]


STAGE_PREFIX = "stage."
_ROLE_REQUIREMENT = {role: kind for kind, role in _ROLE.items()}


def stage_capability(spec, plugin_id: str = "") -> CapabilitySpec:
    """A processing stage: its model role is required, its optional models are improvements."""
    requires = (_ROLE_REQUIREMENT[spec.model_role],) if spec.model_role in _ROLE_REQUIREMENT else ()
    improves = tuple(DEPENDENCY_PREFIX + item for item in spec.model_dependencies)
    return CapabilitySpec(STAGE_PREFIX + spec.id, spec.display_label, requires, improves, plugin_id=plugin_id)
