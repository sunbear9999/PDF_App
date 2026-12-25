"""Explicit empty requirements, legacy adapters and displayed limits agree at runtime."""
import pytest

from core.models.analysis_requirements import normalize_requirements, template_prerequisites
from core.models.artifact_types import artifact_type_choices
from core.models.intelligence_models import StageSpec
from core.registries.analysis_mode_registry import AnalysisModeRegistry, AnalysisModeSpec
from core.registries.intelligence_stage_registry import IntelligenceStageRegistry
from core.services.intelligence.analysis_mode_service import AnalysisModeService
from core.services.intelligence.analysis_prerequisite_service import AnalysisPrerequisiteService
from core.services.intelligence.artifact_edit_schema import artifact_type_choices as legacy_type_choices
from tests.test_universal_intelligence_system import PM


def test_absent_requirements_use_legacy_adapter_but_explicit_empty_remains_empty():
    assert normalize_requirements(None, ['sentence']) == [
        {'artifact_types': ['sentence'], 'match': 'any', 'scope': 'selection'}]
    assert normalize_requirements([], ['sentence']) == []
    assert template_prerequisites({})['artifact_requirements'][0]['artifact_types'] == ['argument_unit']
    assert template_prerequisites({'artifact_requirements': []})['artifact_requirements'] == []
    registry = AnalysisModeRegistry()
    default = registry.validate(AnalysisModeSpec('legacy', 'Legacy', '', required_artifact_types=['sentence']))
    empty = registry.validate(AnalysisModeSpec('explicit', 'Explicit', '', required_artifact_types=['sentence'],
                                              artifact_requirements=[]))
    assert default.artifact_requirements
    assert empty.artifact_requirements == []
    assert registry.validate(empty).artifact_requirements == []


def test_saved_template_empty_groups_survive_registration_resolution_and_readiness():
    pm, registry = PM(), AnalysisModeRegistry()
    template = {'id': 'no_gate', 'title': 'No artificial gate', 'required_stages': [],
                'artifact_requirements': [], 'node_types': ['entity.claim', 'entity.quote'],
                'relation_types': ['relation.supports']}
    spec = registry.validate(registry.saved_template_spec(template))
    registry.register(spec)
    service = AnalysisModeService(registry, project_manager=pm)
    params = service._resolve_params(spec, {'source_id': 's1'})
    assert params['analysis_prerequisites'] == dict(required_stages=[], artifact_requirements=[])
    assert AnalysisPrerequisiteService(pm).check(spec, params)['ready']
    assert service.readiness(spec.id, {'source_id': 's1'})['ready']
    # Removing a gate is not proof that an empty source contains a useful argument.
    assert pm.db_intelligence.list_artifacts(limit=1) == []


def test_disabled_stages_are_rejected_by_the_shared_mode_validator():
    stages = IntelligenceStageRegistry()
    stages.register(StageSpec(id='disabled', enabled=False))
    registry = AnalysisModeRegistry(stage_registry=stages)
    with pytest.raises(ValueError, match='Unknown required intelligence stage'):
        registry.register(AnalysisModeSpec('invalid', 'Invalid', '', required_stages=['disabled']))


def test_template_one_section_and_one_quote_limits_are_identical_after_compilation():
    registry = AnalysisModeRegistry()
    template = dict(id='small', limits={'max_sections': 1, 'max_analysis_quotes': 1, 'max_quotes_per_chunk': 1})
    compiled = registry.validate(registry.saved_template_spec(template)).graph_contract
    assert compiled['evidence_selection'] == dict(max_sections=1, max_quotes=1, quotes_per_section=1)


def test_shared_artifact_vocabulary_is_compatible_and_extension_driven():
    assert artifact_type_choices(['plugin.observation']) == legacy_type_choices(['plugin.observation'])
    assert {'note', 'sentence', 'argument_unit', 'plugin.observation'} <= set(artifact_type_choices(['plugin.observation']))
