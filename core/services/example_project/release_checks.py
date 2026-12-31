"""Checks that a built example carries nothing private and works on every system. Used by ``validator``."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

from core.services.example_project import files, vector_index
from core.services.example_project.bundle import ASSETS_SUFFIX, CHROMA_SUFFIX, SOURCES, read_json

# A folder that names a person. "example.gov/home/page" in a text is not one.
PERSONAL = re.compile(r"(?<![\w.])(?:/(?:home|Users|media|run/media)/|[A-Za-z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/))[^/\\\s\"']+")
WINDOWS_PATH = 259
# "C:\\Users\\<20 letters>\\AppData\\Local\\Papyrus\\example_projects\\", and what a kept copy's folder adds to the name.
LONGEST_ROOT, LONGEST_KEPT = 80, len(" - kept 2026-12-28 12.30 (2)")


def check_personal(project: Path, conn: sqlite3.Connection, report: Any) -> None:
    found = [("The project", *item) for item in personal_paths(conn)]
    index = Path(f"{project}{CHROMA_SUFFIX}", "chroma.sqlite3")
    if index.is_file():
        with files.closed_project(index) as vectors:
            found += [("The search index", *item) for item in personal_paths(vectors)]
    for what, path, where, count in found:
        report.problems.append(f"{what} contains a personal folder: {path} ({count}× in {where}). "
                               "See “Before you start” in README.md.")
    if not found:                       # text of deleted rows can stay behind in a file
        for file in (project, index):
            if file.is_file() and PERSONAL.search(file.read_bytes().decode("latin-1")):
                report.problems.append(f"{file.name} still holds a personal folder in unused parts of the file.")


def personal_paths(conn: sqlite3.Connection) -> Iterator[tuple[str, str, int]]:
    """(folder, table.column, rows) for each column that names somebody's folder."""
    def found(value: Any) -> int:
        text = value.decode("utf-8", "ignore") if isinstance(value, bytes) else value
        return int(isinstance(text, str) and PERSONAL.search(text) is not None)
    conn.create_function("names_a_person", 1, found, deterministic=True)
    tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    for table in (name for name in tables if "_fts_" not in name):
        for (_number, column, *_rest) in conn.execute(f'PRAGMA table_info("{table}")').fetchall():
            count, sample = conn.execute(f'SELECT COUNT(*), MIN("{column}") FROM "{table}" '
                                         f'WHERE names_a_person("{column}")').fetchone()
            if count:
                text = sample.decode("utf-8", "ignore") if isinstance(sample, bytes) else sample
                yield PERSONAL.search(text).group(0), f"{table}.{column}", count


def check_lengths(bundle: Any, project: Path, report: Any) -> None:
    """Windows programs commonly fail on paths longer than 259 characters."""
    base = LONGEST_ROOT + len(project.stem) + LONGEST_KEPT
    for path in project.parent.rglob("*"):
        inside = path.relative_to(project.parent).as_posix()
        if path.is_file() and base + 1 + len(inside) > WINDOWS_PATH:
            report.problems.append(f"{inside} is too long for Windows. Shorten the file name by "
                                   f"{base + 1 + len(inside) - WINDOWS_PATH} characters.")


def check_proofs(bundle: Any, project: Path, report: Any) -> None:
    """The licence sentence is really on the page it is said to be on."""
    import fitz
    try:
        entries = read_json(bundle.folder / SOURCES)["documents"]
    except (ValueError, KeyError, TypeError):
        return                          # reported with the texts
    for entry in entries:
        proof, path = entry.get("licence_proof") or {}, Path(f"{project}{ASSETS_SUFFIX}", str(entry.get("file")))
        if not proof.get("text") or path.suffix.lower() != ".pdf" or not path.is_file():
            continue
        with fitz.open(str(path)) as doc:
            page = int(proof.get("page") or 0)
            text = doc[page - 1].get_text() if 0 < page <= len(doc) else ""
        if _plain(proof["text"]) not in _plain(text):
            report.problems.append(f"{SOURCES}: the licence_proof of {entry['file']} is not on page {proof.get('page')}.")


def _plain(text: str) -> str:
    return re.sub(r"[\s-]+", "", text).casefold()


def check_coverage(manager: Any, project: Path, report: Any) -> None:
    """Every passage of every document can be found by meaning."""
    from core.services.intelligence.artifact_embedding_service import ArtifactEmbeddingService
    index = Path(f"{project}{CHROMA_SUFFIX}")
    if not index.is_dir():
        return                          # reported with the index
    with vector_index.opened_copy(index) as client:
        try:
            collection = client.get_collection("pdf_workspace")
        except Exception:
            return
        service = ArtifactEmbeddingService(manager, SimpleNamespace(collection=collection))
        eligible = 0
        for source in manager.list_sources():
            found = service.coverage(source["id"])
            eligible += found.eligible
            if found.missing:
                report.problems.append(f"{source['title']}: {len(found.missing)} of {found.eligible} passages are not in "
                                       "the search index. Run the Embeddings stage again and rebuild.")
        report.facts.append(f"{eligible} passages can be searched by meaning")
