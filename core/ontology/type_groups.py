"""Which node types each core edge accepts, defined once for plugin and blueprint edges."""
from core.models.ontology_model import EntityType as E

CLAIM_LIKE = [E.CLAIM.value, E.FINDING.value, E.COUNTERARGUMENT.value, E.REASONING.value]
EVIDENCE_ITEMS = [E.QUOTE.value, E.EVIDENCE.value, E.BENCHMARK.value, E.DATA_TABLE.value, E.CHART.value]
EVIDENCE_SOURCES = EVIDENCE_ITEMS + CLAIM_LIKE + [E.ASSUMPTION.value]
ARGUMENT_TARGETS = CLAIM_LIKE + [E.METHOD.value, E.ASSUMPTION.value]
CRITIQUE_TARGETS = ARGUMENT_TARGETS + [E.SOURCE.value, E.BENCHMARK.value, E.QUOTE.value, E.CHART.value]
ANSWER_SOURCES = CLAIM_LIKE + EVIDENCE_ITEMS + [E.TEXT.value, E.SECTION.value]
SCOPED = CLAIM_LIKE + [E.METHOD.value, E.BENCHMARK.value, E.QUESTION.value]
BLOCKERS = [E.GAP.value, E.QUESTION.value]
BLOCKED = CLAIM_LIKE + [E.QUESTION.value, E.SECTION.value, E.ASSUMPTION.value]
VERSIONED = EVIDENCE_ITEMS + CLAIM_LIKE + [E.SOURCE.value]
SYNTHESIZED = CLAIM_LIKE + [E.QUOTE.value, E.BENCHMARK.value, E.QUESTION.value, E.GAP.value]
MEASURES = [E.METHOD.value, E.BENCHMARK.value, E.DATA_TABLE.value, E.CHART.value]
MEASURED = [E.CONCEPT.value, E.CLAIM.value, E.QUESTION.value, E.FINDING.value]
