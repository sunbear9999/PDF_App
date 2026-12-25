"""MethodologyService: the one entry point for the Methodology Library, for the app and plugins.

Reads are safe on any thread. Imports and indexing go through ``tasks`` (background jobs,
Qt thread only). The library is app-wide; only the choices made for a project (which profile,
grounding on or off, include project evidence) are kept in that project's metadata.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Sequence

from core.services.methodology.bundled import BundledBooks
from core.services.methodology.library import MethodologyLibrary
from core.services.methodology.profiles import MethodologyProfiles
from core.services.methodology.reading_targets import ReadingTargets
from core.services.methodology.retrieval import MethodologyRetriever
from core.services.methodology.vectors import PassageVectors

_GENERIC = re.compile(r"(?:chapter)?[\s\d.:]*(?:preface|introduction|conclusion|summary|contents|acknowledge?ments?)\W*", re.I)
PROJECT_KEYS = {"profile_id": "methodology_profile_id", "grounding": "methodology_grounding",
                "project_evidence": "methodology_project_evidence"}
# change -> the part of the service that performs it
EDITS = {"project_choice": "", "create": "profiles", "update": "profiles", "duplicate": "profiles", "delete": "profiles",
         "set_default": "profiles", "add_source": "profiles", "remove_source": "profiles", "set_source": "profiles",
         "update_metadata": "library", "remove_document": "library"}
ALLOWED_CHOICES = {"grounding": ("", "on", "off"), "project_evidence": ("", "on", "off")}


class MethodologyService:
    allow_without_project = True
    manages_project_locks = True      # its own database and lock; it never holds the project's
    db = None                         # ArtifactTaskRunner contract: not bound to a project
    project_manager = None

    def __init__(self, library: MethodologyLibrary, bundled_folder: str, stages: Any, *, llm_manager: Any = None,
                 reranker: Any = None, projects: Any = None) -> None:
        self.library = library
        self.profiles = MethodologyProfiles(library)
        self.bundled = BundledBooks(bundled_folder, library, self.profiles)
        self.vectors = PassageVectors(library, llm_manager, self.bundled.index)
        self.retriever = MethodologyRetriever(library, self.vectors, reranker)
        self.targets = ReadingTargets(library)
        self.stages = stages
        self.tasks: Any = None        # MethodologyTasks, attached by the factory on the Qt thread
        self._projects = projects

    # ---------------------------------------------------- choices per project
    def project_choices(self) -> Dict[str, str]:
        """Saved choices of the open project; "" means "not chosen"."""
        if self._projects is None or not getattr(self._projects, "project_filepath", None):
            return dict.fromkeys(PROJECT_KEYS, "")
        return {name: str(self._projects.get_metadata(key, "") or "") for name, key in PROJECT_KEYS.items()}

    def set_project_choice(self, name: str, value: str) -> bool:
        """Save a choice with the open project. False when no project is open."""
        if name not in PROJECT_KEYS:
            raise ValueError(f"Unknown methodology choice: {name}")
        if value not in ALLOWED_CHOICES.get(name, (value,)):
            raise ValueError(f"“{value}” is not a valid value for {name}.")
        if self._projects is None or not getattr(self._projects, "project_filepath", None):
            return False
        self._projects.set_metadata(PROJECT_KEYS[name], value)
        return True

    def active_profile(self, override_id: str = "") -> Dict[str, Any]:
        """This question's profile: conversation choice, then project choice, then the app default.
        ``fell_back`` holds the id of a chosen profile that no longer exists."""
        return self.profiles.resolve(override_id, self.project_choices()["profile_id"])

    # ----------------------------------------------------------------- reads
    def overview(self) -> Dict[str, Any]:
        """Everything the library window shows."""
        coverage = self.vectors.coverage()
        documents = self.library.sources()
        for document in documents:
            document["meaning"] = coverage.get(document["current_version"] or "", {"total": 0, "done": 0})
        return {"documents": documents, "profiles": self.profiles.list(), "choices": self.project_choices(),
                "meaning_available": bool(self.vectors.identity()), "missing_vectors": self.vectors.missing(),
                "not_included": self.bundled.not_included(), "notice": self.bundled.notice(),
                "extensions": self.library.reader.supported_extensions()}

    def bar_state(self) -> Dict[str, Any]:
        """What the Brainstorm controls need."""
        return {"profiles": self.profiles.list(), "choices": self.project_choices(),
                "default_id": self.profiles.default_id()}

    # --------------------------------------------------------------- changes
    def edit(self, action: str, arguments: Dict[str, Any]) -> Any:
        """One quick change by name (see ``EDITS``); open windows are told to reload."""
        owner = EDITS.get(action)
        if owner is None:
            raise ValueError(f"Unknown library change: {action}")
        if action == "project_choice":
            result = self.set_project_choice(**arguments)
        else:
            result = getattr(getattr(self, owner), action)(**arguments)
        if action == "remove_document":
            self.vectors.release()
        if self.tasks is not None:
            self.tasks.jobs.changed.emit()
        return result

    def headings(self, profile: Dict[str, Any], max_chars: int) -> List[str]:
        """A sample of chapter headings, taken in turn from each document, to show the planner what exists."""
        sources = {s["id"]: s for s in self.library.sources()}
        lists = [self._chapters(sources[link["source_id"]]) for link in profile["sources"]
                 if link["enabled"] and link["source_id"] in sources]
        found, used = [], 0
        while any(lists):
            for chapters in lists:
                if not chapters:
                    continue
                heading = chapters.pop(0)
                if used + len(heading) + 1 > max_chars:
                    return found
                if heading not in found:
                    found.append(heading)
                    used += len(heading) + 1
        return found

    def _chapters(self, source: Dict[str, Any]) -> List[str]:
        rows = self.library.db.rows("SELECT section, MIN(idx) AS n FROM passages WHERE version_id=? AND role='body' "
                                    "GROUP BY section ORDER BY n", (source["current_version"] or "",))
        names = [" ".join(json.loads(row["section"])[0].split())[:90].translate({123: None, 125: None})
                 for row in rows if json.loads(row["section"])]
        names = [name for name in dict.fromkeys(names) if len(name) > 3 and name != source["title"]
                 and not _GENERIC.fullmatch(name)]
        step = max(1, len(names) // 20)              # spread over the whole book, not its first chapters
        return names[::step]

    def search(self, text: str, source_ids: Optional[Sequence[str]] = None, limit: int = 30) -> List[Dict[str, Any]]:
        return self.retriever.search_library(text, source_ids, limit)

    # --------------------------------------------------------------- reading
    def owns(self, path: str) -> bool:
        return self.library.files.contains(path)

    def citation_target(self, card: Dict[str, Any]):
        return self.targets.citation(card)

    def document_target(self, source_id: str):
        return self.targets.document(source_id)

    def selection_source_snapshot(self, source_path: str, block_ids: Any = None) -> Dict[str, Any]:
        """Text for the shared reader (same call the project's reader service answers)."""
        return self.targets.snapshot(source_path)

    # ------------------------------------------------------------- lifecycle
    def pack_handler(self):
        from core.services.methodology.pack import ProfilePack
        self.pack = getattr(self, "pack", None) or ProfilePack(self)
        return self.pack.handler()

    def shutdown(self) -> None:
        if self.tasks is not None:
            self.tasks.shutdown()
        self.vectors.release()


__all__ = ["MethodologyService", "PROJECT_KEYS"]
