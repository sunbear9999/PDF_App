"""Measured cosine-similarity defaults (provisional, dev documents only).

Source: ``tools/extraction_eval/similarity_calibration.py`` on the dev gold
documents with nomic-embed-text through its ``EmbeddingProfile`` (2026-12-20,
``tests/benchmarks/results/similarity_calibration_2026-12-20.json``). Proxy
labels: a passage "matches" a term when it contains it, so related passages
without the exact words count as misses and precision is understated.

* PASSAGE: best-F1 threshold of the term→sentence curve (P .50 / R .62 proxy;
  separation AUC .959, vs .531 before the profile fix).
* ENTITY: a term against entity names; 95th percentile of different names (.594).
* MERGE: entity name against entity name; 95th percentile of different names
  (.733), rounded up so merge suggestions stay cautious.

One similarity slider moves all of them together: a user setting ``t`` for
passages uses ``t + ENTITY_OFFSET`` for entity names (see ``entity_threshold``).
"""
from __future__ import annotations

PASSAGE = 0.65
ENTITY = 0.60
MERGE = 0.75
TITLE = PASSAGE          # bibliography titles are short passages; not separately measured
MIN = 0.30
MAX = 1.00
ENTITY_OFFSET = ENTITY - PASSAGE


def clamp(value: float) -> float:
    return max(MIN, min(MAX, float(value)))


def entity_threshold(passage_threshold: float) -> float:
    """The entity-name threshold that corresponds to a passage threshold."""
    return clamp(passage_threshold + ENTITY_OFFSET)
