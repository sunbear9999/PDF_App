"""What the bundled example project consists of, and reading it.

``assets/example_project/`` holds the owner's finished example (see its README.md). A build without
one is normal: then nothing offers it.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from core.utils import app_paths
from core.utils.file_hash import file_sha256

FORMAT = 1
MANIFEST, ARCHIVE, OBJECTS, SOURCES, NOTICE = (
    "manifest.json", "project.zip", "objects.json", "SOURCES.json", "NOTICE.txt")
CONTENT_FILES = (ARCHIVE, OBJECTS, SOURCES, NOTICE)
CHROMA_SUFFIX, ASSETS_SUFFIX = "_chroma_db", "_assets"
MARK_KEY = "example_project"            # project metadata: this file is a copy of the example
PLACEHOLDER = "CHANGE ME"               # what ``init`` writes where the owner must decide


class ExampleError(ValueError):
    """The example cannot be used; the text says why, for a user."""


@dataclass(frozen=True)
class ExampleBundle:
    folder: Path
    id: str
    version: str
    title: str
    summary: str
    project_file: str
    manifest: dict[str, Any] = field(default_factory=dict)

    @property
    def embedding_model(self) -> str:
        return str((self.manifest.get("embedding") or {}).get("model") or "")

    @property
    def mark(self) -> dict[str, str]:
        return {"id": self.id, "version": self.version}


def bundle_folder() -> Path:
    return Path(app_paths.resource("assets", "example_project"))


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def is_text(value: Any) -> bool:
    """Filled in by the owner, not left as ``init`` wrote it."""
    return isinstance(value, str) and bool(value.strip()) and PLACEHOLDER not in value


_NOT_IN_NAMES = re.compile(r'[/\\:*?"<>|\x00-\x1f]')
_WINDOWS_DEVICES = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", re.I)


def is_plain_name(value: Any) -> bool:
    """A file name without any folder, allowed on every system."""
    return (isinstance(value, str) and bool(value.strip()) and value == value.strip() and not value.endswith(".")
            and not _NOT_IN_NAMES.search(value) and not _WINDOWS_DEVICES.fullmatch(value))


def read_bundle(folder: Optional[Path] = None) -> ExampleBundle:
    """The example in ``folder``. Reads only the small manifest; contents are checked when it is opened."""
    folder = Path(folder or bundle_folder())
    if not (folder / MANIFEST).is_file():
        raise ExampleError("The example project is not included in this version.")
    try:
        manifest = read_json(folder / MANIFEST)
    except (OSError, ValueError) as exc:
        raise ExampleError(f"The example project's description cannot be read ({exc}).") from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("archive"), dict):
        raise ExampleError("The example project is not finished: it has not been built yet.")
    if manifest.get("format") != FORMAT:
        raise ExampleError("The example project was made for another version of Papyrus.")
    for key in ("id", "version", "title", "summary"):
        if not is_text(manifest.get(key)):
            raise ExampleError(f"The example project's description lacks '{key}'.")
    name = manifest.get("project_file")
    if not is_plain_name(name) or not str(name).lower().endswith(".pdfproj"):
        raise ExampleError("The example project's description names no project file.")
    missing = [item for item in CONTENT_FILES if not (folder / item).is_file()]
    if missing:
        raise ExampleError(f"The example project is incomplete: {', '.join(missing)} is missing.")
    return ExampleBundle(folder, str(manifest["id"]), str(manifest["version"]), str(manifest["title"]),
                         str(manifest["summary"]), str(name), manifest)


def is_intact(bundle: ExampleBundle) -> bool:
    """The archive is the one the manifest describes."""
    return bundle.manifest["archive"].get("sha256") == file_sha256(str(bundle.folder / ARCHIVE))


def object_names(folder: Optional[Path] = None) -> dict[str, dict[str, Any]]:
    """The author's names for things in the example; empty when there is no example."""
    try:
        data = read_json(Path(folder or bundle_folder()) / OBJECTS)
    except (OSError, ValueError):
        return {}
    return {name: entry for name, entry in data.items() if isinstance(entry, dict)} if isinstance(data, dict) else {}
