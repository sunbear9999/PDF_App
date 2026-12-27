"""Computers with different things installed, for capability tests. Nothing real is looked at."""
from __future__ import annotations

from dataclasses import replace

from core.models.capability_models import ModelFact, SetupFacts
from core.registries.capability_registry import CapabilityRegistry
from core.registries.intelligence_stage_registry import IntelligenceStageRegistry, builtin_stage_specs
from core.services.system.capability_builtins import register_builtin_capabilities
from core.services.system.capability_service import CapabilityService

SMALL_MODELS = ("spacy_md", "gliner_multi", "geonames_gazetteer", "language_id", "sentence_role_enhancer",
                "sentence_classifier", "nli_relation", "cross_encoder", "tesseract_ocr", "whisper_small")
CHAT = ModelFact("gemma4:e2b", frozenset({"chat", "vision"}))
TEXT_CHAT = ModelFact("llama3.2:3b", frozenset({"chat"}))
EMBED = ModelFact("nomic-embed-text:latest", frozenset({"embedding"}))

NONE = SetupFacts(known=True, backends={"ollama": False, "llamacpp": False},
                  backend_names={"ollama": "Ollama", "llamacpp": "llama.cpp"},
                  suggested={"chat": ("gemma4:e2b", "Gemma 4 E2B (4.6 GB)"),
                             "embedding": ("nomic-embed-text", "Nomic Embed Text (270 MB)"),
                             "vision": ("gemma4:e2b", "Gemma 4 E2B (4.6 GB)")},
                  dependencies=dict.fromkeys(SMALL_MODELS, "missing"),
                  dependency_labels={"gliner_multi": "Multilingual names (GLiNER)", "tesseract_ocr": "Tesseract OCR"})
_OLLAMA = replace(NONE, backends={"ollama": True, "llamacpp": False}, backend_id="ollama", running=True,
                  embedding_model="nomic-embed-text")
EMBEDDINGS_ONLY = replace(_OLLAMA, models=(EMBED,))
CHAT_ONLY = replace(_OLLAMA, models=(TEXT_CHAT,))
SMALL_ONLY = replace(NONE, dependencies=dict.fromkeys(SMALL_MODELS, "ready"))
LLAMACPP = replace(NONE, backends={"ollama": False, "llamacpp": True}, backend_id="llamacpp", running=True,
                   models=(TEXT_CHAT, ModelFact("nomic-embed.gguf", frozenset({"embedding"}))))
EVERYTHING = replace(_OLLAMA, models=(CHAT, EMBED), dependencies=dict.fromkeys(SMALL_MODELS, "ready"),
                     piper=True, voices=1, programs=frozenset({"ffmpeg", "soffice"}))


class Reader:
    def __init__(self, facts: SetupFacts) -> None:
        self.facts = facts

    def read(self) -> SetupFacts:
        return self.facts

    def installing(self):
        return self.facts.installing


def capability_service(facts: SetupFacts = NONE, bus=None) -> CapabilityService:
    stages = IntelligenceStageRegistry()
    for spec in builtin_stage_specs():
        stages.register(spec)
    registry = CapabilityRegistry()
    register_builtin_capabilities(registry, stages)
    service = CapabilityService(registry, Reader(facts), bus, stages=stages)
    service.refresh_now()
    return service


def install(service: CapabilityService, facts: SetupFacts) -> None:
    """The computer changed, and Papyrus has noticed."""
    service._reader.facts = facts
    service.refresh_now()
