"""What a feature needs, and what is known about it on this computer right now."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, FrozenSet, Mapping, Tuple, Union

# Reasons a requirement is not met, from "nothing there" to "nearly".
CHECKING = "checking"
NOT_INSTALLED = "not_installed"
MODEL_MISSING = "model_missing"
WRONG_MODEL = "wrong_model"
SWITCHED_OFF = "not_enabled"
NOT_RUNNING = "not_running"
INSTALLING = "installing"
HIDDEN = "not_released"


@dataclass(frozen=True)
class ModelFact:
    id: str
    tags: FrozenSet[str] = frozenset()          # chat, embedding, vision


@dataclass(frozen=True)
class SetupFacts:
    """One reading of the computer. Immutable, so any thread may use it."""
    known: bool = False
    backends: Mapping[str, bool] = field(default_factory=dict)          # id → installed
    backend_names: Mapping[str, str] = field(default_factory=dict)
    backend_id: str = ""
    running: bool = False
    switched_off: bool = False
    models: Tuple[ModelFact, ...] = ()
    chosen: Mapping[str, str] = field(default_factory=dict)             # model role → model id
    embedding_model: str = ""                   # the one the backend really uses
    suggested: Mapping[str, Tuple[str, str]] = field(default_factory=dict)  # chat/embedding/vision → (id, name and size)
    dependencies: Mapping[str, str] = field(default_factory=dict)       # id → ready/missing/broken
    dependency_labels: Mapping[str, str] = field(default_factory=dict)
    enabled_settings: FrozenSet[str] = frozenset()                      # optional models on in this project
    dependency_settings: Mapping[str, str] = field(default_factory=dict)
    piper: bool = False
    voices: int = 0
    programs: FrozenSet[str] = frozenset()
    installing: FrozenSet[str] = frozenset()                            # keys of InstallManager jobs


@dataclass(frozen=True)
class Missing:
    """One thing the user can do something about."""
    reason: str
    text: str                   # completes "… needs <text>"
    target: str = ""            # the item in AI Setup, or "" when Papyrus cannot install it
    help_topic: str = ""


@dataclass(frozen=True)
class RequirementState:
    id: str
    label: str
    installed: bool = False     # verified files or a program are present
    configured: bool = False    # chosen, and of the right kind
    enabled: bool = True        # switched on for this app or project
    running: bool = False
    missing: Tuple[Missing, ...] = ()
    detail: str = ""            # by name: "Ollama with the embedding model Nomic Embed Text"

    @property
    def met(self) -> bool:
        return not self.missing

    @property
    def by_name(self) -> str:
        """The programs and models meant, or the label when there is no name to give."""
        return self.detail or self.label


@dataclass(frozen=True)
class RequirementSpec:
    id: str
    label: str
    check: Callable[[SetupFacts], RequirementState]
    plugin_id: str = ""


AnyOf = Tuple[str, ...]


@dataclass(frozen=True)
class CapabilitySpec:
    """``requires`` must all be met; a tuple inside it means any one of them is enough."""
    id: str
    label: str                                          # starts a sentence: "Chat needs …"
    requires: Tuple[Union[str, AnyOf], ...] = ()
    improves: Tuple[str, ...] = ()                      # used when present, never needed
    fallback: str = ""                                  # what happens without the improvements
    feature: str = ""                                   # release switch, see release_availability
    help_topic: str = ""
    plugin_id: str = ""


@dataclass(frozen=True)
class CapabilityState:
    id: str
    label: str
    requirements: Tuple[RequirementState, ...] = ()     # the ones that count (best of each "any of")
    improvements: Tuple[RequirementState, ...] = ()     # not met, so results could be better
    fallback: str = ""
    hidden: bool = False                                # not part of this version

    @property
    def available(self) -> bool:
        return not self.hidden and all(item.met for item in self.requirements)

    @property
    def installed(self) -> bool:
        return all(item.installed for item in self.requirements)

    @property
    def configured(self) -> bool:
        return all(item.configured for item in self.requirements)

    @property
    def enabled(self) -> bool:
        return all(item.enabled for item in self.requirements)

    @property
    def running(self) -> bool:
        return self.available and all(item.running for item in self.requirements)

    @property
    def missing(self) -> Tuple[Missing, ...]:
        return tuple(entry for item in self.requirements for entry in item.missing)

    @property
    def reason(self) -> str:
        return HIDDEN if self.hidden else next((entry.reason for entry in self.missing), "")

    @property
    def target(self) -> str:
        """The item to open in AI Setup."""
        return next((entry.target for entry in self.missing if entry.target), "")

    @property
    def help_topic(self) -> str:
        return next((entry.help_topic for entry in self.missing if entry.help_topic), "")

    @property
    def message(self) -> str:
        if self.available:
            return ""
        if self.hidden:
            return f"{self.label} is not part of this version."
        if self.reason == CHECKING:
            return "Checking what is installed…"
        return f"{self.label} needs {join_words([entry.text for entry in self.missing])}."

    @property
    def improvement_message(self) -> str:
        labels = [item.label for item in self.improvements]
        if not labels:
            return ""
        return f"Works now. {join_words(labels)} would improve it. {self.fallback}".strip()

    @property
    def improvement_target(self) -> str:
        return next((entry.target for item in self.improvements for entry in item.missing if entry.target), "")


def join_words(words) -> str:
    words = list(dict.fromkeys(words))
    return " and ".join([", ".join(words[:-1]), words[-1]] if len(words) > 1 else words)


