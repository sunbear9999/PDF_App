"""Put the books that ship with Papyrus (assets/methodology) into the library once.

Runs in the background at start-up. A bundled book the user removed is not put back; a
newer edition shipped with an update replaces the old one and keeps the old version for
earlier citations. A missing or damaged asset is reported, never treated as installed.
"""
from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, List

from core.services.methodology.library import READY, MethodologyLibrary, Progress, _quiet
from core.services.methodology.prepared_index import PreparedIndex
from core.services.methodology.profiles import DEFAULT_PROFILE_ID, MethodologyProfiles

METADATA_KEYS = ("title", "authors", "publisher", "published", "source_url", "acquisition_url", "licence", "licence_url",
                 "attribution", "modifications", "third_party", "excluded_documents", "share_alike", "redistributable",
                 "original_sha256", "licence_evidence")


class BundledBooks:
    def __init__(self, folder: str, library: MethodologyLibrary, profiles: MethodologyProfiles) -> None:
        self.folder, self.library, self.profiles = folder, library, profiles
        self.index = PreparedIndex(folder, self.manifest().get("meaning_index") or {}, library)

    def manifest(self) -> Dict[str, Any]:
        try:
            with open(os.path.join(self.folder, "manifest.json"), encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def not_included(self) -> List[Dict[str, Any]]:
        """Books recommended for the default profile that are not shipped, with the reason."""
        have = {str(s["title"]).casefold() for s in self.library.sources()}
        return [b for b in self.manifest().get("not_included", []) if str(b.get("title", "")).casefold() not in have]

    def notice(self) -> str:
        try:
            with open(os.path.join(self.folder, "NOTICE.txt"), encoding="utf-8") as handle:
                return handle.read()
        except OSError:
            return ""

    def pending(self, restore: bool = False) -> List[Dict[str, Any]]:
        documents, found = self.manifest().get("documents", []), []
        for document in documents:
            source = self.library.source(document["id"])
            if source is None or (source["removed"] and restore) or (
                    not source["removed"] and (source["checksum"] != document["sha256"] or source["status"] != READY)):
                found.append(document)
        return found

    def provision(self, *, restore: bool = False, progress: Progress = _quiet,
                  cancelled: Callable[[], bool] = lambda: False) -> Dict[str, Any]:
        added, problems = [], []
        if not self.manifest():
            return {"added": [], "problems": ["The included methodology books are missing from this installation."]}
        pending = self.pending(restore)
        for number, document in enumerate(pending, 1):
            progress(f"Adding “{document['title']}”", number, len(pending))
            path = os.path.join(self.folder, os.path.basename(document["file"]))
            try:
                if not os.path.isfile(path) or self.library.files.checksum(path, cancelled) != document["sha256"]:
                    raise ValueError("the included file is missing or damaged")
                self._install(document, path, cancelled)
                added.append(document["title"])
            except (ValueError, OSError) as exc:
                problems.append(f"{document['title']}: {exc}")
        return {"added": added, "problems": problems}

    def install_index(self) -> List[str]:
        """Give the included books their shipped meaning search. Returns problems for the user."""
        try:
            self.index.install()
            return []
        except (ValueError, OSError) as exc:
            return [f"Meaning search: {exc}"]

    def _install(self, document: Dict[str, Any], path: str, cancelled) -> None:
        source = self.library.source(document["id"])
        first_time = source is None or source["removed"]
        details = {key: document[key] for key in METADATA_KEYS if key in document}
        details["original_name"] = document["file"]
        result = self.library.import_document(path, details, source_id=document["id"], origin="bundled",
                                              cancelled=cancelled)
        if first_time:
            self.profiles.add_source(DEFAULT_PROFILE_ID, result["source_id"])


