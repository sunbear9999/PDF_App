"""Entity embeddings stage: bring the entity-name index in step with the project's entities.

Entities are project-wide, so a run for any source reconciles the whole index
(``EntityIndexService.sync``): it embeds new and renamed entities and removes
vectors of entities that were merged, retired or removed. An unchanged index
costs one ledger comparison and no embedding calls.
"""
from __future__ import annotations

from typing import Any

from core.models.intelligence_models import ModelRole
from core.models.producer_contract import ProducerBlocked, ProducerContext, ProducerResult
from core.models.producer_models import MethodKind, ProducerIdentity


class EntityEmbeddingsProducer:
    producer_id = "entity_embeddings"

    def __init__(self, entity_index_service: Any, model_role_service: Any = None) -> None:
        self._index = entity_index_service
        self._roles = model_role_service

    def identity(self, context: ProducerContext) -> ProducerIdentity:
        model = ""
        if self._roles:
            try:
                model = self._roles.resolve_role(ModelRole.EMBEDDING.value) or ""
            except Exception:
                model = ""
        return ProducerIdentity(
            producer_id=self.producer_id, producer_version=context.producer_version,
            method_kind=MethodKind.LEARNED.value, backend="embedding", model_id=model,
            fallback_reason="" if model else "no embedding model is configured",
        )

    def run(self, context: ProducerContext) -> ProducerResult:
        if self._index is None or not self._index.available():
            raise ProducerBlocked(
                "Waiting for an embedding model: local AI is disabled or no vector index is open.")
        counts = self._index.sync(cancel_check=context.cancel_check)
        context.raise_if_cancelled()
        return ProducerResult(identity=self.identity(context), diagnostics=dict(counts))
