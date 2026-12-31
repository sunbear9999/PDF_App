"""Checks a built example before it is packaged. ``problems`` stop a release, ``warnings`` do not."""
from __future__ import annotations

import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.services.example_project import files, objects, release_checks, vector_index, working_copy
from core.services.example_project.builder import REMOVED, SOURCE_FIELDS, database_version, stage_versions
from core.services.example_project.bundle import (
    ARCHIVE, ASSETS_SUFFIX, CHROMA_SUFFIX, NOTICE, OBJECTS, SOURCES, ExampleBundle, ExampleError, is_text, read_bundle,
    read_json,
)
from core.utils.file_hash import file_sha256

MAX_ARCHIVE_BYTES = 95 * 1024 * 1024    # GitHub refuses files of 100 MB


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)


def validate(folder: Path) -> Report:
    report = Report()
    try:
        bundle = read_bundle(folder)
    except ExampleError as exc:
        report.problems.append(str(exc))
        return report
    _check_texts(bundle, report)
    size = (bundle.folder / ARCHIVE).stat().st_size
    report.facts.append(f"{ARCHIVE}: {size / 1024 / 1024:.1f} MB, {len(bundle.manifest.get('documents') or [])} documents")
    if size > MAX_ARCHIVE_BYTES:
        report.problems.append(f"{ARCHIVE} is larger than 95 MB, which GitHub does not accept.")
    with tempfile.TemporaryDirectory(prefix="papyrus-example-", ignore_cleanup_errors=True) as scratch:
        try:
            project = working_copy.make_copy(bundle, Path(scratch, "Prüfung ü"))
        except ExampleError as exc:
            report.problems.append(str(exc))
            return report
        release_checks.check_proofs(bundle, project, report)
        release_checks.check_lengths(bundle, project, report)
        with files.closed_project(project) as conn:
            _check_project(bundle, project, conn, report)
        _check_index(bundle, project, report)
        _check_opens(bundle, project, report)
    return report


def _check_texts(bundle: ExampleBundle, report: Report) -> None:
    if not is_text((bundle.folder / NOTICE).read_text(encoding="utf-8")):
        report.problems.append(f"{NOTICE} is not filled in.")
    try:
        entries = {entry.get("file"): entry for entry in read_json(bundle.folder / SOURCES)["documents"]}
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        report.problems.append(f"{SOURCES} cannot be read ({type(exc).__name__}).")
        return
    for document in bundle.manifest.get("documents") or []:
        entry = entries.pop(document["file"], None) or {}
        open_fields = [key for key in SOURCE_FIELDS if not is_text(entry.get(key))]
        if open_fields:
            report.problems.append(f"{SOURCES}: {document['file']} lacks {', '.join(open_fields)}.")
        if entry.get("sha256") != document["sha256"]:
            report.problems.append(f"{SOURCES}: {document['file']} is not the file its license was checked for. "
                                   "Check the license in this file and enter its sha256.")
        if not (entry.get("licence_proof") or {}).get("text"):
            report.warnings.append(f"{SOURCES}: {document['file']} has no licence_proof (page and text) from the file itself.")
        if entry.get("may_be_redistributed") is not True:
            report.problems.append(f"{SOURCES}: {document['file']} is not marked as allowed to be redistributed.")
    report.warnings += [f"{SOURCES}: {name} is not in the project." for name in entries]


def _check_project(bundle: ExampleBundle, project: Path, conn: sqlite3.Connection, report: Report) -> None:
    release_checks.check_personal(project, conn, report)
    _check_objects(bundle, conn, report)
    _check_versions(bundle, conn, report)
    _check_documents(bundle, project, conn, report)


def _check_objects(bundle: ExampleBundle, conn: sqlite3.Connection, report: Report) -> None:
    try:
        named = read_json(bundle.folder / OBJECTS)
    except ValueError as exc:
        report.problems.append(f"{OBJECTS} cannot be read ({exc}).")
        return
    problems = objects.objects_problems(named)
    report.problems += problems
    if problems:
        return
    for name, entry in named.items():
        if objects.find(conn, entry["kind"], entry["id"]) is None:
            report.problems.append(f"{OBJECTS}: '{name}' names a {entry['kind']} that is not in the project.")
    report.facts.append(f"{len(named)} named objects")


def _check_versions(bundle: ExampleBundle, conn: sqlite3.Connection, report: Report) -> None:
    from core.registries.intelligence_stage_registry import builtin_stage_specs
    current = {spec.id: str(spec.producer_version or "") for spec in builtin_stage_specs()}
    for stage, versions in stage_versions(conn).items():
        old = [version for version in versions if stage in current and version != current[stage]]
        if old:
            report.warnings.append(f"The results of '{stage}' were made by version {', '.join(old)}; this Papyrus has "
                                   f"{current[stage]}. They stay readable, but Papyrus will call them out of date.")
    report.facts.append(f"Database version {database_version(conn)}")


def _check_documents(bundle: ExampleBundle, project: Path, conn: sqlite3.Connection, report: Report) -> None:
    assets = Path(f"{project}{ASSETS_SUFFIX}")
    for source, path in conn.execute("SELECT id, path FROM sources").fetchall():
        actual = Path(path)
        if path.startswith(f"{REMOVED}/"):
            report.warnings.append(f"{actual.name} was removed from the project, but text taken from it may still be in it. "
                                   "If it must not be shared, build from a project it was never added to.")
            continue
        if not actual.is_file():
            report.problems.append(f"{actual.name} is not linked to its file in a fresh copy.")
            continue
        processed = {row[0] for row in conn.execute(
            "SELECT content_hash FROM intelligence_source_revisions WHERE source_id = ? AND content_hash != ''", (source,))}
        if processed and file_sha256(path) not in processed:
            report.warnings.append(f"{actual.relative_to(assets)} changed after it was processed, for example by "
                                   "highlighting in it. Process it again and rebuild, or its results count as out of date.")


def _check_index(bundle: ExampleBundle, project: Path, report: Report) -> None:
    index, recorded = Path(f"{project}{CHROMA_SUFFIX}"), bundle.manifest.get("embedding") or {}
    if not index.is_dir() or not recorded.get("model"):
        report.warnings.append("The project has no search index, so the example cannot show search by meaning.")
        return
    try:
        found = vector_index.describe(index)
        same = vector_index.agreement(index, recorded.get("searches") or [])
    except BaseException as exc:            # Chroma's Rust core raises panics outside Exception
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        report.problems.append(f"The search index cannot be read ({type(exc).__name__}: {exc}).")
        return
    if any(found[key] != recorded.get(key) for key in ("dimensions", "vectors")):
        report.problems.append("The search index is not the one the manifest describes.")
    if same < vector_index.SAME:
        report.problems.append(f"Searching the index gives other results here than where it was built ({same:.0%} the same).")
    if recorded.get("searches"):
        report.facts.append(f"{len(recorded['searches'])} recorded searches give {same:.0%} the same results")
    current = vector_index.recipe(recorded["model"])
    if any(current[key] != recorded.get(key) for key in current if key != "digest"):
        report.problems.append("The search index was made by other rules than this Papyrus searches by. Run the "
                               "Embeddings stage again and rebuild.")
    if not recorded.get("digest"):
        report.warnings.append("The exact copy of the embedding model is not recorded. Build with Ollama running.")
    elif current["digest"] not in ("", recorded["digest"]):
        report.warnings.append(f"This computer has another copy of {recorded['model']} than the index was made with.")
    report.facts.append(f"Index: {found['vectors']} vectors of {found['dimensions']} numbers, {recorded['model']} "
                        f"{(recorded.get('digest') or '')[:12]}, {recorded.get('made_by')}")


def _check_opens(bundle: ExampleBundle, project: Path, report: Report) -> None:
    from core.project_manager import ProjectManager
    manager = ProjectManager()
    try:
        if not manager.load_project(str(project)):
            report.problems.append(f"Papyrus cannot open the example: {manager.last_error}")
        elif len(manager.list_sources()) != len(bundle.manifest.get("documents") or []):
            report.problems.append("The opened example does not list all its documents.")
        else:
            release_checks.check_coverage(manager, project, report)
    finally:
        if manager._conn is not None:
            manager._conn.close()
