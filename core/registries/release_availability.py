"""Which unfinished features this version shows. The single switch for each of them.

``on`` shows a feature, ``beta`` shows it with a label, ``hidden`` removes it from docks, menus,
shortcuts, help and tutorials. What a hidden feature saved earlier stays readable. Developers can
try another setting with ``PAPYRUS_FEATURES=analysis_mode=beta,research_agent=on``.
"""
from __future__ import annotations

import os
from typing import Dict

ON, BETA, OFF = "on", "beta", "hidden"

RESEARCH_AGENT = "research_agent"
ANALYSIS_MODE = "analysis_mode"
WEB_COMPANION = "web_companion"
BIAS_LAB = "bias_lab"
BLUEPRINT_TOOLS = "blueprint_tools"     # Blueprint Editor, Custom Tools and Extract Claims
BOARD_AI = "board_ai"                   # Draft Outline, Find Weakpoints, Suggest Groups
METHODS_GUIDANCE = "methods_guidance"   # Brainstorm answers from the Methodology Library
CHART_DATA = "chart_data"               # a vision model reads the values of a chart

RELEASE: Dict[str, str] = {
    RESEARCH_AGENT: OFF,
    ANALYSIS_MODE: OFF,             # shown only after its reliability test, by the owner's decision
    WEB_COMPANION: OFF,
    BIAS_LAB: OFF,                  # its scores have not been checked against anything
    BLUEPRINT_TOOLS: OFF,           # may run scripts; Extract Claims never gets to show its list
    BOARD_AI: BETA,
    METHODS_GUIDANCE: BETA,
    CHART_DATA: BETA,
}
# Built-in blueprints that serve one of these features, for lists that name blueprints.
BLUEPRINT_FEATURES: Dict[str, str] = {
    "LIBRA Bias Lab": BIAS_LAB, "Research Agent Planner": RESEARCH_AGENT, "Document Analysis": ANALYSIS_MODE,
    "intelligence_analysis_mode": ANALYSIS_MODE, "Blueprint Architect": BLUEPRINT_TOOLS,
    "Keyword Density Analyzer (Python)": BLUEPRINT_TOOLS, "Blank Workflow": BLUEPRINT_TOOLS,
    "Extract Claims": BLUEPRINT_TOOLS,
}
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
