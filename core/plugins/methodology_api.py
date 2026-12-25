"""``api.methodology``: the Methodology Library for plugins.

    def on_load(self, api):
        api.methodology.register_stage(ResearchStage("clinical_trials", "Clinical trials", ...))

    # off the Qt thread (api.tasks):
    passages = api.methodology.search("choosing a control group")

Stages registered here are removed when the plugin unloads. Documents and profiles belong to
the user: plugins can read them and ask for an import, which runs as a visible background job.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict, List, Sequence

from core.registries.research_stage_registry import default_registry


class MethodologyPluginApi:
    def __init__(self, core: Any, plugin_id: str) -> None:
        self._core, self._plugin_id = core, plugin_id or "_unknown"

    @property
    def _service(self):
        service = getattr(self._core, "methodology_service", None)
        if service is None:
            raise RuntimeError("The Methodology Library is not available.")
        return service

    def register_stage(self, stage: Any) -> None:
        """Add a ``ResearchStage`` the Brainstorm planner may choose."""
        default_registry().register(replace(stage, plugin_id=self._plugin_id))

    def profiles(self) -> List[Dict[str, Any]]:
        return self._service.profiles.list()

    def documents(self) -> List[Dict[str, Any]]:
        return self._service.library.sources()

    def search(self, text: str, source_ids: Sequence[str] = (), limit: int = 20) -> List[Dict[str, Any]]:
        """Keyword search; returns exact passages with their document, section and page."""
        return self._service.search(text, list(source_ids) or None, limit)

    def import_files(self, paths: Sequence[str], profile_id: str = "") -> None:
        self._service.tasks.import_files(list(paths), profile_id)

    def _cleanup(self) -> None:
        default_registry().remove_by_plugin(self._plugin_id)


__all__ = ["MethodologyPluginApi"]
