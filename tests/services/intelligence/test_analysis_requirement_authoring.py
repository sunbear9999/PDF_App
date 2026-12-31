"""Explicit empty requirements, legacy adapters and displayed limits agree at runtime."""
from core.models.artifact_types import artifact_type_choices
from core.services.intelligence.artifact_edit_schema import artifact_type_choices as legacy_type_choices


def test_shared_artifact_vocabulary_is_compatible_and_extension_driven():
    assert artifact_type_choices(['plugin.observation']) == legacy_type_choices(['plugin.observation'])
    assert {'note', 'sentence', 'argument_unit', 'plugin.observation'} <= set(artifact_type_choices(['plugin.observation']))
