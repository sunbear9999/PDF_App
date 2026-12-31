"""Makes a tidy copy of the author's project to build the example from. The original is only read.

Two steps, so nothing is stored that the author has not seen: ``propose`` writes ``documents.json`` with a
file name and the details each document states about itself; the author corrects it and sets ``checked``
to true; ``prepare`` then makes the copy with those names and details.
"""
from __future__ import annotations

import re
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from core.services.example_project import files, vector_index
from core.services.example_project.bundle import ASSETS_SUFFIX, CHROMA_SUFFIX, ExampleError, is_plain_name, read_json, write_json
from core.services.project.project_lock import ProjectLock
from core.utils.file_hash import file_sha256
from core.utils.file_ops import display_name

DOCUMENTS = "documents.json"
DETAILS = ("title", "authors", "year", "journal", "doi")
TITLE_IN_NAME = 60
VIEW_KEYS = ("intelligence_browser_preferences", "document_explorer_tags_as_folders")   # the author's own view of the project


def propose(project: Path, folder: Path) -> Path:
    """Write what the documents say about themselves, for the author to correct."""
    import fitz
    from core.citation_manager import CitationManager
    from core.evaluation.document_identity import licence_statement
    entries = []
    with files.closed_project(project) as conn:
        paths = _documents(conn)
    for path in paths:
        details = CitationManager(None).extract_metadata(path)
        licence: dict[str, Any] = {}
        if path.lower().endswith(".pdf"):
            with fitz.open(path) as doc:
                licence = licence_statement(doc)
        entry = {"file": display_name(path), "sha256": file_sha256(path), **{key: str(details.get(key) or "") for key in DETAILS}}
        entries.append({**entry, "new_name": _name(entry, Path(path)), "licence": "", "licence_url": "",
                        "licence_proof": licence})
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / DOCUMENTS, {"checked": False, "documents": entries})
    return folder / DOCUMENTS


def _documents(conn: sqlite3.Connection) -> list[str]:
    paths = [row[0] for row in conn.execute("SELECT path FROM sources WHERE NOT (json_valid(state_json) AND "
                                            "COALESCE(json_extract(state_json, '$.is_removed'), 0)) ORDER BY path")]
    missing = [display_name(path) for path in paths if not Path(path).is_file()]
    if missing:
        raise ExampleError(f"Not where the project expects them: {', '.join(missing)}.")
    return paths


def _name(entry: dict[str, Any], path: Path) -> str:
    """"Schwaab 2021 - The role of urban trees.pdf": short, and allowed on every system."""
    first = re.split(r",|;|\band\b", entry["authors"])[0].split()
    title = re.sub(r"\s+", " ", re.sub(r'[/\\:*?"<>|\x00-\x1f]+', " ", entry["title"] or path.stem)).strip()
    if len(title) > TITLE_IN_NAME:
        title = title[:TITLE_IN_NAME].rsplit(" ", 1)[0]
    lead = " ".join(filter(None, (first[-1] if first else "", entry["year"])))
    return f"{lead} - {title}".strip(" -.") + path.suffix.lower()


def prepare(project: Path, folder: Path) -> tuple[Path, list[str]]:
    """The tidy copy, and what was done to it."""
    lock = ProjectLock()                # nobody may write to the project while it is copied
    blocked = lock.switch_to(str(Path(project).resolve()))
    if blocked:
        raise ExampleError(blocked)
    try:
        return _prepare(project, folder)
    finally:
        lock.release()


def _prepare(project: Path, folder: Path) -> tuple[Path, list[str]]:
    project, folder = Path(project).resolve(), Path(folder)
    entries = _checked(folder)
    target = folder / project.name
    if target.exists():
        raise ExampleError(f"{target} exists already. Choose another folder, or remove it first.")
    with files.closed_project(project) as source:
        renamed = _renamed(_documents(source), entries)
        copy = sqlite3.connect(str(target))
        try:
            source.backup(copy)
        finally:
            copy.close()
    documents = Path(f"{target}{ASSETS_SUFFIX}")
    if Path(f"{project}{ASSETS_SUFFIX}").is_dir():
        shutil.copytree(f"{project}{ASSETS_SUFFIX}", documents)
    (documents / "sources").mkdir(parents=True, exist_ok=True)
    moved = {old: str((documents / "sources" / entry["new_name"]).resolve()) for old, entry in renamed.items()}
    for old, new in moved.items():
        shutil.copyfile(old, new)
    with files.closed_project(target, write=True) as conn:
        files.move_sources(conn, moved.get)
        done = [f"{display_name(old)}  →  {display_name(new)}" for old, new in moved.items()]
        done += _tidy(conn)
        places = files.source_places(conn)
    _store_details(target, {moved[old]: entry for old, entry in renamed.items()})
    if Path(f"{project}{CHROMA_SUFFIX}").is_dir():
        shutil.copytree(f"{project}{CHROMA_SUFFIX}", f"{target}{CHROMA_SUFFIX}")
        vector_index.rewrite(Path(f"{target}{CHROMA_SUFFIX}"), places)
    return target, done


def _checked(folder: Path) -> list[dict[str, Any]]:
    data = read_json(folder / DOCUMENTS)
    if data.get("checked") is not True:
        raise ExampleError(f'Read {folder / DOCUMENTS}, correct it, and set "checked" to true. Then run this again.')
    names = [str(entry.get("new_name") or "") for entry in data["documents"]]
    wrong = [name for name in names if not is_plain_name(name)]
    if wrong:
        raise ExampleError(f"Windows does not allow these file names: {', '.join(wrong)}.")
    if len({name.casefold() for name in names}) != len(names):
        raise ExampleError("Two documents have the same new name.")
    return data["documents"]


def _renamed(paths: list[str], entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_hash = {entry.get("sha256"): entry for entry in entries}
    found = {path: by_hash.get(file_sha256(path)) for path in paths}
    changed = [display_name(path) for path, entry in found.items() if entry is None]
    if changed:
        raise ExampleError(f"New or changed since {DOCUMENTS} was written: {', '.join(changed)}. Write it again.")
    return found


def _tidy(conn: sqlite3.Connection) -> list[str]:
    """A neutral starting view, without tables of plugins the example does not use."""
    done = []
    removed = conn.execute(f"DELETE FROM metadata WHERE key IN ({','.join('?' * len(VIEW_KEYS))})", VIEW_KEYS).rowcount
    if removed:
        done.append(f"{removed} saved view settings removed")
    tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'plugin\\_%' ESCAPE '\\'")]
    for table in tables:
        conn.execute(f'DROP TABLE "{table}"')
    if tables:
        done.append(f"{len(tables)} plugin tables removed")
    return done


def _store_details(target: Path, entries: dict[str, dict[str, Any]]) -> None:
    """Through the project's own citation records, so the Citations view and the Essay Writer have them."""
    from core.project_manager import ProjectManager
    manager = ProjectManager()
    if not manager.load_project(str(target)):
        raise ExampleError(f"Papyrus cannot open the copy: {manager.last_error}")
    try:
        for path, entry in entries.items():
            url = f"https://doi.org/{entry['doi']}" if entry.get("doi") else ""
            manager.upsert_citation({"doc_id": path, "url": url, **{key: entry.get(key, "") for key in DETAILS}})
    finally:
        manager._conn.close()


def source_entry(project: Path, sha256: str) -> dict[str, Any]:
    """What ``documents.json`` beside a prepared project says for SOURCES.json. Permission stays the author's word."""
    try:
        entries = read_json(Path(project).parent / DOCUMENTS)["documents"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    entry = next((item for item in entries if item.get("sha256") == sha256), {})
    found = {"title": entry.get("title"), "authors": entry.get("authors"), "licence": entry.get("licence"),
             "licence_url": entry.get("licence_url"), "licence_proof": entry.get("licence_proof"),
             "obtained_from": f"https://doi.org/{entry['doi']}" if entry.get("doi") else ""}
    return {key: value for key, value in found.items() if value}
