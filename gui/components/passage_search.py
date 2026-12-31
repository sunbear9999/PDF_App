"""Searches the project's passages off the Qt thread, for every place that lists them.

    runner = passage_runner(app_context, self)
    runner.completed.connect(...)               # runner.result: see EvidenceCandidateService.find
    runner.start("find", query=text)
"""
from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QObject

from core.services.knowledge.evidence_candidates import EvidenceCandidateService
from gui.components.artifact_tasks import ArtifactTaskRunner


def passage_runner(app_context, parent: QObject) -> ArtifactTaskRunner:
    """``start`` returns False when this window has no search service."""
    retrieval = getattr(app_context, "hybrid_retrieval_service", None)
    service = EvidenceCandidateService(retrieval) if retrieval is not None else None
    place = SimpleNamespace(passages=service, bus=getattr(app_context, "bus", None))
    return ArtifactTaskRunner(place, parent, service_name="passages")
