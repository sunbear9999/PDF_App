"""What can be installed, in the words of someone who wants to get something done.

Each item names what it makes possible and what it costs. Goals group items; one item can serve
several goals. Nothing here downloads anything: see ``setup_installer``.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Tuple

from core.models.capability_models import SetupFacts
from core.registries.capability_registry import DEPENDENCY_PREFIX

GB = 1000 ** 3
MB = 1000 ** 2
OFFLINE = "Works without internet once installed"
# Ollama's own installers, looked up 2026-12-25: 2.11 GB for Windows, 1.76 GB for Linux.
PROGRAM_BYTES = {"ollama": int(2.1 * GB) if sys.platform == "win32" else int(1.8 * GB), "llamacpp": 25 * MB}


@dataclass(frozen=True)
class SetupItem:
    target: str                     # "backend:ollama", "model:gemma4:e2b", "dependency:gliner_multi", …
    name: str
    enables: str                    # one plain sentence
    download_bytes: int = 0         # 0: not known before it starts
    needs: str = ""                 # disk and memory, in words
    note: str = ""
    backend_id: str = ""            # for models
    setting_key: str = ""           # optional model that a project must also switch on
    after_install: str = ""         # what is possible now
    help_topic: str = "core.llm.overview"

    @property
    def kind(self) -> str:
        return self.target.partition(":")[0]

    @property
    def ident(self) -> str:
        return self.target.partition(":")[2]

    @property
    def job_key(self) -> str:
        """The key its installation has in the application's queue."""
        return f"model:{self.backend_id}:{self.ident}" if self.kind == "model" else self.target


@dataclass(frozen=True)
class SetupGoal:
    id: str
    title: str
    summary: str
    items: Tuple[SetupItem, ...] = ()
    extras: Tuple[SetupItem, ...] = ()      # helpful, never installed together with the rest
    each_on_its_own: bool = False           # a collection to choose from, without "install all"


def size_text(size: int) -> str:
    if size <= 0:
        return ""
    return f"{size / GB:.1f} GB" if size >= GB else f"{max(1, round(size / MB))} MB"


# (id, name, enables, bytes, needs, note, setting, after)
_DEPENDENCIES = (
    ("gliner_multi", "Names in any language (GLiNER)",
     "Finds more people, organizations and places, also in languages other than English.", 1_173_462_393,
     "600 MB on disk. About 0.8 GB of memory while it reads; about 2.5 GB free once, while installing.", "",
     "use_gliner", "Papyrus can use it to find names in this project."),
    ("geonames_gazetteer", "Place names (GeoNames)",
     "Recognizes towns, regions and countries by checking them against a world list.", 15 * MB,
     "40 MB on disk. Almost no memory.", "", "use_gazetteer", "Papyrus can check places against the world list."),
    ("language_id", "Language recognizer (GlotLID)",
     "Tells which language each passage is in, so names are read correctly in mixed-language sources.", 424_570_582,
     "430 MB on disk. About 0.5 GB of memory while it reads.", "", "use_language_model",
     "Papyrus can recognize the language of each passage."),
    ("nli_relation", "Agreement checker",
     "Suggests which passages may support or contradict each other. You review every suggestion.", 169_589_847,
     "170 MB on disk.", "", "", "It is used the next time relations are suggested or evidence is searched."),
    ("cross_encoder", "Result sorter (reranker)", "Puts the most relevant search results and evidence first.",
     23_854_895, "24 MB on disk.", "Also helps when you search by words only.", "",
     "It is used from your next search on."),
    ("tesseract_ocr", "Scanned pages (Tesseract)", "Reads the text in scanned PDFs and photos of pages.", 30 * MB,
     "", "On Linux your system may ask for your password.", "",
     "Open a scanned PDF to read its text."),
    ("whisper_small", "Recordings to text (Whisper)", "Writes out the speech in audio and video files.", 486_212_372,
     "490 MB on disk. About 0.7 GB of memory while it works.", "", "",
     "Open a recording and choose Transcribe."),
)


def dependency_items() -> Dict[str, SetupItem]:
    return {ident: SetupItem(DEPENDENCY_PREFIX + ident, name, enables, size, needs, note, setting_key=setting,
                             after_install=after)
            for ident, name, enables, size, needs, note, setting, after in _DEPENDENCIES}


def build_goals(facts: SetupFacts, backends: Mapping[str, object], voice=None) -> List[SetupGoal]:
    """Goals for this computer: an installed backend is kept, otherwise Ollama is suggested."""
    optional = dependency_items()
    backend_id = facts.backend_id or "ollama"
    program = _backend_item(backend_id, backends.get(backend_id))
    embedding = _model_item("embedding", facts, backend_id, backends.get(backend_id))
    chat = _model_item("chat", facts, backend_id, backends.get(backend_id))
    return [
        SetupGoal("words", "Read, take notes and search by words",
                  "Nothing to install. Reading, highlights, notes, the workspace, citations, timelines and "
                  "rule-based names all work without any model."),
        SetupGoal("meaning", "Search by meaning",
                  "Finds passages that say the same thing in other words. This is not a chatbot: it needs no chat "
                  "model and writes nothing.", _present(program, embedding), (optional["cross_encoder"],)),
        SetupGoal("extraction", "Find names, places and arguments more accurately",
                  "Small models, each for one task. None of them writes text, and none needs Ollama. "
                  "Papyrus works without them; choose the ones you want.",
                  tuple(optional[key] for key in ("gliner_multi", "geonames_gazetteer", "language_id",
                                                  "nli_relation")), each_on_its_own=True),
        SetupGoal("chat", "Chat, brainstorm and AI writing help",
                  "A generative model that runs on this computer. It writes text and can be wrong, so check what it "
                  "says. This is the largest download and needs the most memory.",
                  _present(program, chat), _present(embedding)),
        SetupGoal("media", "Scans, recordings and reading aloud", "Choose the ones you want.",
                  (optional["tesseract_ocr"], optional["whisper_small"], *_speech(voice)), each_on_its_own=True),
    ]


def _present(*items: Optional[SetupItem]) -> Tuple[SetupItem, ...]:
    return tuple(item for item in items if item is not None)


def _backend_item(backend_id: str, spec) -> Optional[SetupItem]:
    if spec is None:
        return None
    note = "Search by meaning and chat share it. Installing it does not install a chat model."
    if backend_id == "ollama":
        note += " A much smaller program, llama.cpp (25 MB), is in the full list below; choose one before you index " \
                "sources, because changing later means indexing again."
    return SetupItem(f"backend:{backend_id}", spec.name, "Runs language models on this computer.",
                     PROGRAM_BYTES.get(backend_id, 0), "", note)


def _model_item(kind: str, facts: SetupFacts, backend_id: str, spec) -> Optional[SetupItem]:
    model_id = facts.suggested.get(kind, ("", ""))[0]
    info = next((model for model in getattr(spec, "catalog", None) or [] if model.id == model_id), None)
    if info is None:
        return None
    enables = {"embedding": "Turns passages into numbers that can be compared by meaning.",
               "chat": "Answers questions, brainstorms and drafts, using your sources."}[kind]
    memory = f"About {info.requires_vram_gb:g} GB of memory while it works." if info.requires_vram_gb else ""
    note = "With 8 GB of memory, answers can take a minute or more." if kind == "chat" else ""
    return SetupItem(f"model:{model_id}", info.name, enables, int(info.size_gb * GB), memory, note, backend_id)


def _speech(voice) -> Tuple[SetupItem, ...]:
    piper = SetupItem("program:piper", "Reading aloud (Piper)", "Reads text aloud. Also needs a voice.", 25 * MB,
                      help_topic="core.tts.overview")
    if voice is None:
        return (piper,)
    return piper, SetupItem(f"voice:{voice.id}", f"Voice: {voice.name}", "A natural English voice for Piper.",
                            int(voice.size_mb * MB), help_topic="core.tts.overview")


# ------------------------------------------------------------- what is there

def installed(item: SetupItem, facts: SetupFacts) -> str:
    """"" when it is not there, else what to say. Something equivalent counts."""
    if item.kind == "backend":
        return "Installed" if facts.backends.get(item.ident) else ""
    if item.kind == "model":
        return _installed_model(item, facts)
    if item.kind == "dependency":
        if item.ident == "whisper_small" and "whisper_cache" in facts.programs:
            return "Already on this computer"
        return "Installed" if facts.dependencies.get(item.ident) == "ready" else ""
    if item.kind == "program":
        return "Installed" if facts.piper else ""
    return "A voice is installed" if facts.voices else ""


def _installed_model(item: SetupItem, facts: SetupFacts) -> str:
    from core.services.system.capability_builtins import CHAT, EMBEDDING, model_for
    kind = EMBEDDING if facts.suggested.get("embedding", ("",))[0] == item.ident else CHAT
    if any(model.id.removesuffix(":latest") == item.ident.removesuffix(":latest") for model in facts.models):
        return "Installed"
    found = model_for(kind, facts)
    return f"You already have {found.id}, which works too" if found is not None else ""


def damaged(item: SetupItem, facts: SetupFacts) -> bool:
    return item.kind == "dependency" and facts.dependencies.get(item.ident) in {"broken", "incompatible"}


def can_switch_on(item: SetupItem, facts: SetupFacts) -> bool:
    """Installed, but this project does not use it yet."""
    return bool(item.setting_key) and bool(installed(item, facts)) and item.setting_key not in facts.enabled_settings


def still_needed(goal: SetupGoal, facts: SetupFacts) -> List[SetupItem]:
    return [item for item in goal.items if not installed(item, facts)]
