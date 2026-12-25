"""Build the Methodology Library for an app core. Papyrus still starts when the library cannot be opened."""
from __future__ import annotations

import os
from typing import Any, Tuple

from core.registries.research_stage_registry import default_registry
from core.services.methodology.document_reader import DocumentReader
from core.services.methodology.jobs import MethodologyJobs
from core.services.methodology.library import MethodologyLibrary
from core.services.methodology.service import MethodologyService
from core.services.methodology.tasks import PREPARE_ACTION, MethodologyTasks


def build(core: Any, section_extractor: Any, assets_folder: str) -> Tuple[Any, str]:
    """(service, "") or (None, reason). Qt thread."""
    try:
        reader = DocumentReader(core.source_format_registry, core.document_parser_registry, section_extractor)
        library = MethodologyLibrary(os.path.join(core.user_data_dir, "methodology"), reader)
        service = MethodologyService(library, assets_folder, default_registry(), llm_manager=core.llm_manager,
                                     reranker=core.cross_encoder_reranker, projects=core.project_manager)
    except Exception as exc:                    # damaged, newer or unwritable: its files are left as they are
        reason = f"The Methodology Library could not be opened: {exc}"
        print(f"[Methodology] {reason}")
        core.notification_service.notify(reason, "warning", title="Methodology Library", key="methodology.unavailable")
        return None, reason
    service.tasks = MethodologyTasks(service, MethodologyJobs(core.process_registry), _ocr_workers(core))
    core.notification_service.register_action(PREPARE_ACTION, lambda _payload: service.tasks.prepare_meaning(), on_ui=True)
    return service, ""


def _ocr_workers(core: Any):
    from core.services.document.ocr_app_service import OCR_WORKER_BYTES
    memory = core.memory_manager_service
    return lambda maximum: memory.reserve(0, "OCR", per_worker=OCR_WORKER_BYTES, max_workers=maximum).workers


__all__ = ["build"]
