"""Which unfinished features this version shows. The single switch for each of them.

``on`` shows a feature, ``beta`` shows it with a label, ``hidden`` removes it from docks, menus,
shortcuts, help and tutorials. What a hidden feature saved earlier stays readable. Developers can
try another setting with ``PAPYRUS_FEATURES=board_ai=on,chart_data=hidden``.
"""
from __future__ import annotations

import os
from typing import Dict

from core.registries import local_features

ON, BETA, OFF = "on", "beta", "hidden"

BOARD_AI = "board_ai"                   # Draft Outline, Find Weakpoints, Suggest Groups
METHODS_GUIDANCE = "methods_guidance"   # Brainstorm answers from the Methodology Library
CHART_DATA = "chart_data"               # a vision model reads the values of a chart

RELEASE: Dict[str, str] = {
    BOARD_AI: BETA,
    METHODS_GUIDANCE: BETA,
    CHART_DATA: BETA,
}
# Features still being built, and the blueprints that belong to them: only on a developer's computer.
RELEASE.update(local_features.call("features", default={}))
BLUEPRINT_FEATURES: Dict[str, str] = local_features.call("feature_blueprints", default={})
ENV = "PAPYRUS_FEATURES"


def state(feature: str) -> str:
    """Unknown features are ordinary ones, so they are on."""
    for entry in os.environ.get(ENV, "").split(","):
        name, _, value = entry.strip().partition("=")
        if name == feature and value in (ON, BETA, OFF):
            return value
    return RELEASE.get(feature, ON)


def is_available(feature: str) -> bool:
    return state(feature) != OFF


def is_beta(feature: str) -> bool:
    return state(feature) == BETA


def label(feature: str, text: str) -> str:
    """``text`` as the interface shows it: marked while the feature is a beta."""
    return f"{text} (Beta)" if is_beta(feature) else text
