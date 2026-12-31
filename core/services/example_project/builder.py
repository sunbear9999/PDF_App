"""Packs a finished project as the bundled example. Reads the project; never changes it."""
from __future__ import annotations

import datetime
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from core.db.intelligence_fts_index import FTS_TABLE
from core.help.project_progress import KEY as PROGRESS_KEY
from core.services.ai.llm_settings_service import OVERRIDES_METADATA_KEY
from core.services.example_project import files, vector_index
from core.services.example_project.bundle import (
    ARCHIVE, ASSETS_SUFFIX, CHROMA_SUFFIX, FORMAT, MANIFEST, MARK_KEY, NOTICE, OBJECTS, PLACEHOLDER, SOURCES,
    ExampleError, is_plain_name, is_text, read_json, write_json,
)
from core.services.example_project.prepare import source_entry
from core.services.intelligence.model_role_service import MODEL_ROLE_METADATA_KEY
from core.services.project.project_lock import ProjectLock
from core.services.project.source_relink_service import FOLDER_KEY
from core.utils.file_hash import file_sha256
from core.utils.file_ops import display_name
from core.version import __version__

NEUTRAL_ROOT = "/papyrus-example"       # where the packed project believes it is, on nobody's computer
REMOVED = f"{NEUTRAL_ROOT}/removed"      # records of documents that are no longer in the project
PRIVATE_TABLES = ("ai_prompt_traces", "ai_audit_log", "intelligence_jobs", "intelligence_retrieval_cache")
CHAT_TABLE = "chat_messages"
PRIVATE_KEYS = (PROGRESS_KEY, FOLDER_KEY, MARK_KEY, MODEL_ROLE_METADATA_KEY, OVERRIDES_METADATA_KEY, "research_agent_session",
                "active_rag_docs", "global_ai_settings", "custom_search_url")
SOURCE_FIELDS = ("title", "authors", "obtained_from", "licence", "permission")


def init(folder: Path) -> list[str]:
    """Write the files the owner fills in. Existing ones are left alone."""
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    texts = {"id": "papyrus-example", "version": "1", "title": PLACEHOLDER, "summary": f"{PLACEHOLDER}: one sentence"}
    for name, content in ((MANIFEST, texts), (OBJECTS, {}), (SOURCES, {"documents": []}),
                          (NOTICE, f"{PLACEHOLDER}: credits and licenses of the documents in the example project\n")):
        if (folder / name).exists():
            continue
        written.append(name)
        if isinstance(content, str):
            (folder / name).write_text(content, encoding="utf-8")
        else:
            write_json(folder / name, content)
    return written


def build(project: Path, folder: Path, *, keep_chats: bool = False) -> dict[str, Any]:
    """Write ``project.zip`` and complete ``manifest.json``. Returns the manifest."""
    project, folder = Path(project).resolve(), Path(folder)
    if project.suffix.lower() != ".pdfproj" or not project.is_file():
        raise ExampleError(f"{project} is not a Papyrus project.")
    if not is_plain_name(project.name):
        raise ExampleError("The project's file name has a character that Windows does not allow.")
    init(folder)
    given = read_json(folder / MANIFEST)
    missing = [key for key in ("id", "version", "title", "summary") if not is_text(given.get(key))]
    if missing:
        raise ExampleError(f"Fill in {', '.join(missing)} in {folder / MANIFEST} first.")
    lock = ProjectLock()
    blocked = lock.switch_to(str(project))
    if blocked:
        raise ExampleError(blocked)
    try:
        with tempfile.TemporaryDirectory(prefix="papyrus-example-") as scratch:
            staged = Path(scratch, "content", project.name)
            staged.parent.mkdir()
            manifest = _pack(project, staged, keep_chats)
            manifest = {"format": FORMAT, **{key: given[key] for key in ("id", "version", "title", "summary")}, **manifest}
            write_json(staged.parent / MANIFEST, {key: manifest[key] for key in ("format", "id", "version")})
            _zip(staged.parent, folder / ARCHIVE)
    finally:
        lock.release()
    manifest["archive"] = {"sha256": file_sha256(str(folder / ARCHIVE)), "bytes": (folder / ARCHIVE).stat().st_size}
    write_json(folder / MANIFEST, manifest)
    _list_sources(folder / SOURCES, manifest["documents"], project)
    return manifest


def _pack(project: Path, staged: Path, keep_chats: bool) -> dict[str, Any]:
    _copy_database(project, staged)
    assets = Path(f"{staged}{ASSETS_SUFFIX}")
    if Path(f"{project}{ASSETS_SUFFIX}").is_dir():
        shutil.copytree(f"{project}{ASSETS_SUFFIX}", assets)
    if Path(f"{project}{CHROMA_SUFFIX}").is_dir():
        shutil.copytree(f"{project}{CHROMA_SUFFIX}", f"{staged}{CHROMA_SUFFIX}")
    documents: list[dict[str, Any]] = []
    with files.closed_project(staged, write=True) as conn:
        gone = _removed(conn)
        _drop_duplicate_text(conn)
        files.move_sources(conn, lambda old: f"{REMOVED}/{gone[old]}/{display_name(old)}" if old in gone
                           else _take_document(old, project, staged, documents))
        places = files.source_places(conn)
        _forget_private(conn, keep_chats)
        facts = _facts(conn)
    _compact(staged)
    index = Path(f"{staged}{CHROMA_SUFFIX}")
    if index.is_dir():
        vector_index.rewrite(index, places)
    facts["embedding"].update({**vector_index.describe(index), "searches": vector_index.searches(index)}
                              if index.is_dir() else {"dimensions": 0, "vectors": 0})
    return {"project_file": project.name, "documents": documents, **facts,
            "made_with": {"papyrus": __version__, "date": datetime.date.today().isoformat()}}


def _copy_database(project: Path, staged: Path) -> None:
    with files.closed_project(project) as source:
        target = sqlite3.connect(str(staged))
        try:
            source.backup(target)
        finally:
            target.close()


def _drop_duplicate_text(conn: sqlite3.Connection) -> None:
    """Parsed text is kept once under the document's id and once more under its path. The second copy has the
    author's folder in its ids and is made again when something asks for it, so it goes when the first exists,
    also when it is from an older version: processing again renews only the first."""
    for table in ("extraction_blocks", "extraction_results", "extraction_citation_index"):
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if "doc_id" not in columns:
            continue
        same = f"twin.extractor_name = {table}.extractor_name" if "extractor_name" in columns else ""
        conn.execute(f"DELETE FROM {table} WHERE EXISTS (SELECT 1 FROM sources s JOIN {table} twin ON twin.doc_id = s.id"
                     f"{' AND ' + same if same else ''} WHERE s.path = {table}.doc_id)")


def _removed(conn: sqlite3.Connection) -> dict[str, int]:
    """Path → number of the documents the author took out of the project; their records remain."""
    rows = conn.execute("SELECT path FROM sources WHERE json_valid(state_json) "
                        "AND json_extract(state_json, '$.is_removed') ORDER BY path").fetchall()
    return {path: number for number, (path,) in enumerate(rows, start=1)}


def _take_document(old: str, project: Path, staged: Path, documents: list[dict[str, Any]]) -> str:
    """Copy one document into the project's own folder; returns the place the packed project records."""
    found = Path(old)
    if not found.is_file():
        raise ExampleError(f"“{display_name(old)}” is not where the project expects it ({old}). "
                           "Open the project in Papyrus and use Locate files first.")
    if not is_plain_name(found.name):
        raise ExampleError(f"“{found.name}” has a name that Windows does not allow. Use the prepare command first.")
    own = Path(f"{project}{ASSETS_SUFFIX}")
    if found.resolve().is_relative_to(own):
        relative = found.resolve().relative_to(own)
    else:
        relative = _free_place(Path(f"{staged}{ASSETS_SUFFIX}"), found.name)
        target = Path(f"{staged}{ASSETS_SUFFIX}", relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(found, target)
    documents.append({"file": relative.as_posix(), "sha256": file_sha256(str(found)), "bytes": found.stat().st_size})
    return f"{NEUTRAL_ROOT}/{project.name}{ASSETS_SUFFIX}/{relative.as_posix()}"


def _free_place(assets: Path, name: str) -> Path:
    number, place = 1, Path("sources", name)
    while (assets / place).exists():
        number += 1
        place = Path("sources", str(number), name)
    return place


def _forget_private(conn: sqlite3.Connection, keep_chats: bool) -> None:
    present = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for table in (*PRIVATE_TABLES, *(() if keep_chats else (CHAT_TABLE,))):
        if table in present:
            conn.execute(f"DELETE FROM {table}")
    conn.executemany("DELETE FROM metadata WHERE key = ?", [(key,) for key in PRIVATE_KEYS])


def _facts(conn: sqlite3.Connection) -> dict[str, Any]:
    """What the results were made with, so another version can tell whether they still fit."""
    models = [row[0] for row in conn.execute(
        "SELECT DISTINCT model_name FROM intelligence_artifact_embeddings WHERE status = 'complete' "
        "AND COALESCE(model_name, '') != ''")]
    distinct = sorted({name.removesuffix(":latest") for name in models})
    if len(distinct) > 1:
        raise ExampleError(f"The project was indexed with several embedding models ({', '.join(distinct)}). "
                           "Run the Embeddings stage again with one of them.")
    return {"embedding": vector_index.recipe(distinct[0]) if distinct else {"model": ""}, "stages": stage_versions(conn),
            "database_version": database_version(conn)}


def stage_versions(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """stage → versions of the latest finished run of each document."""
    found: dict[str, set[str]] = {}
    for stage, version, _source, _when in conn.execute(
            "SELECT stage, producer_version, source_id, MAX(COALESCE(finished_at, created_at, '')) "
            "FROM intelligence_stage_runs WHERE status = 'complete' GROUP BY stage, source_id"):
        found.setdefault(stage, set()).add(str(version or ""))
    return {stage: sorted(versions) for stage, versions in sorted(found.items())}


def database_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COALESCE(MAX(version), 0) FROM intelligence_schema_migrations").fetchone()[0])


def _compact(staged: Path) -> None:
    """Deleted text really leaves the file, and no side files are needed to read it."""
    conn = sqlite3.connect(str(staged), isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = DELETE")
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (FTS_TABLE,)).fetchone():
            conn.execute(f"INSERT INTO {FTS_TABLE}({FTS_TABLE}) VALUES ('optimize')")     # drops words of replaced text
        conn.execute("VACUUM")
    finally:
        conn.close()


def _zip(content: Path, target: Path) -> None:
    partial = target.with_suffix(".part")
    with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(content.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(content).as_posix())
    partial.replace(target)


def _list_sources(path: Path, documents: list[dict[str, Any]], project: Path) -> None:
    """Add documents that have no entry yet; what the owner wrote stays. The checksum ties the licence to this very file."""
    data = read_json(path)
    entries = data.setdefault("documents", [])
    known = {entry.get("file") for entry in entries}
    entries += [{"file": item["file"], "sha256": item["sha256"], **dict.fromkeys(SOURCE_FIELDS, PLACEHOLDER),
                 "may_be_redistributed": False, **source_entry(project, item["sha256"])}
                for item in documents if item["file"] not in known]
    write_json(path, data)
