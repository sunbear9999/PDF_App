"""What each feature needs. One place, so every dock, dialog, menu and help page agrees.

Nothing here looks at the computer: requirements judge a ``SetupFacts`` reading, which
``CapabilityService`` takes in the background.
"""
from __future__ import annotations

import threading
from typing import Dict, Iterable, List, Optional

from core.models.capability_models import (
    CHECKING, HIDDEN, CapabilitySpec, CapabilityState, Missing, RequirementSpec, RequirementState, SetupFacts,
)
from core.registries import release_availability

DEPENDENCY_PREFIX = "dependency:"               # any AI Setup model or program, by catalog id


class CapabilityRegistry:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._requirements: Dict[str, RequirementSpec] = {}
        self._capabilities: Dict[str, CapabilitySpec] = {}

    def register_requirement(self, spec: RequirementSpec) -> None:
        with self._lock:
            self._refuse_takeover(self._requirements.get(spec.id), spec)
            self._requirements[spec.id] = spec

    def register(self, spec: CapabilitySpec) -> None:
        with self._lock:
            self._refuse_takeover(self._capabilities.get(spec.id), spec)
            for requirement in _flat(spec.requires) + list(spec.improves):
                if self._requirement(requirement) is None:
                    raise ValueError(f"Capability '{spec.id}' names an unknown requirement '{requirement}'.")
            self._capabilities[spec.id] = spec

    def remove_by_plugin(self, plugin_id: str) -> None:
        with self._lock:
            for table in (self._capabilities, self._requirements):
                for key in [k for k, spec in table.items() if plugin_id and spec.plugin_id == plugin_id]:
                    del table[key]

    def get(self, capability_id: str) -> Optional[CapabilitySpec]:
        return self._capabilities.get(capability_id)

    def all(self) -> List[CapabilitySpec]:
        with self._lock:
            return list(self._capabilities.values())

    def requirement_ids(self) -> List[str]:
        return list(self._requirements)

    # ------------------------------------------------------------- judging

    def evaluate(self, spec: CapabilitySpec, facts: SetupFacts) -> CapabilityState:
        if spec.feature and not release_availability.is_available(spec.feature):
            return CapabilityState(spec.id, spec.label, hidden=True)
        needed = tuple(self._best(entry, facts) for entry in spec.requires)
        better = tuple(state for state in (self._judge(item, facts) for item in spec.improves) if not state.met)
        return CapabilityState(spec.id, spec.label, needed, better, spec.fallback)

    def _best(self, entry, facts: SetupFacts) -> RequirementState:
        """Of alternatives: one that is met, else the one that is furthest along."""
        states = [self._judge(item, facts) for item in _flat((entry,))]
        return max(states, key=lambda state: (state.met, state.installed + state.configured + state.running))

    def _judge(self, requirement_id: str, facts: SetupFacts) -> RequirementState:
        spec = self._requirement(requirement_id)
        if spec is None:                                    # its plugin was removed
            return RequirementState(requirement_id, requirement_id,
                                    missing=(Missing(HIDDEN, "a plugin that is no longer installed"),))
        if not facts.known:
            return RequirementState(spec.id, spec.label, missing=(Missing(CHECKING, "a check that is still running"),))
        return spec.check(facts)

    def _requirement(self, requirement_id: str) -> Optional[RequirementSpec]:
        found = self._requirements.get(requirement_id)
        if found is None and requirement_id.startswith(DEPENDENCY_PREFIX):
            from core.services.system.capability_builtins import dependency_requirement
            return dependency_requirement(requirement_id[len(DEPENDENCY_PREFIX):])
        return found

    @staticmethod
    def _refuse_takeover(existing, spec) -> None:
        if existing is not None and existing.plugin_id != spec.plugin_id:
            raise ValueError(f"'{spec.id}' is already registered.")


def _flat(entries: Iterable) -> List[str]:
    found: List[str] = []
    for entry in entries:
        found += list(entry) if isinstance(entry, (tuple, list)) else [entry]
    return found
