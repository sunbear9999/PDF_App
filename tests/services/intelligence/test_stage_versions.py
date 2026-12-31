"""Staleness gates that must move together when extraction output changes."""
from core.models.intelligence_models import ProcessingStage
from core.registries.intelligence_stage_registry import builtin_stage_specs
from core.services.extraction.document_extraction_service import _EXTRACTOR_VERSIONS
from core.services.intelligence.artifact_service import EXTRACTION_IDENTITIES
from core.services.intelligence.citation_publication import MATCHER_VERSION
from core.services.intelligence.argument_role_policy import VERSION as ARGUMENT_VERSION


def test_citation_cache_stage_and_unscheduled_identity_are_current():
    stage = next(spec for spec in builtin_stage_specs()
                 if spec.id == ProcessingStage.CITATIONS.value)
    identity = EXTRACTION_IDENTITIES[ProcessingStage.CITATIONS.value]
    assert _EXTRACTOR_VERSIONS["citation_extraction"] == "2.5"
    assert stage.producer_version == "3.5"
    assert identity.producer_version == stage.producer_version
    assert MATCHER_VERSION == "2.2"


def test_block_cache_and_the_stage_that_writes_blocks_move_together():
    from core.services.extraction.document_extraction_service import _BLOCK_PIPELINE_VERSION
    versions = {spec.id: spec.producer_version for spec in builtin_stage_specs()}
    assert versions[ProcessingStage.PARSED_BLOCKS.value] == _BLOCK_PIPELINE_VERSION == "3.7"
    assert _EXTRACTOR_VERSIONS["sentence_segmentation_v3"] == "3.7"
    assert versions[ProcessingStage.SECTIONS.value] == "4.5"


def test_entity_type_decision_cache_and_stage_versions_are_current():
    stage = next(spec for spec in builtin_stage_specs()
                 if spec.id == ProcessingStage.ENTITIES.value)
    assert _EXTRACTOR_VERSIONS["entity_extraction"] == "2.4"
    assert stage.producer_version == "5.1"


def test_argument_policy_and_stage_versions_are_current():
    stage = next(spec for spec in builtin_stage_specs()
                 if spec.id == ProcessingStage.CLAIMS.value)
    assert ARGUMENT_VERSION == "5.3"
    assert stage.producer_version == "5.5"
