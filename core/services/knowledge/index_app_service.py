"""
core/services/knowledge/index_app_service.py

Read-only index coverage: how many project sources have current vectors.

Indexing itself is the Intelligence "Embeddings" stage, queued through the
scheduler/ProcessRegistry at import, from the Intelligence dock, or from the
"Index now" notice (core/services/intelligence/index_coverage.py). There is no
other indexing path; this service never embeds anything.
"""
import os


class IndexAppService:
    """Index status for the Research Assistant's coverage label and plugins."""

    def __init__(self, llm_manager, project_manager, parent=None):
        self.llm = llm_manager
        self.pm = project_manager

    def resolve_sources(self, references=None):
        """Resolve IDs, full paths, basenames, and display titles once."""
        sources = list(self.pm.list_sources(include_removed=False))
        if not references:
            return sources
        refs = {
            str(value).strip() for value in references or []
            if str(value).strip()
        }
        normalized_paths = {
            os.path.normcase(os.path.abspath(os.path.expanduser(value)))
            for value in refs
        }
        lowered = {
            alias.casefold()
            for value in refs
            for alias in (value, os.path.basename(value))
        }
        matched = []
        for source in sources:
            path = str(source.get("path") or "")
            aliases = {
                str(source.get("id") or "").casefold(),
                path.casefold(),
                os.path.basename(path).casefold(),
                str(source.get("title") or "").casefold(),
            }
            normalized = (
                os.path.normcase(os.path.abspath(os.path.expanduser(path)))
                if path else ""
            )
            if aliases.intersection(lowered) or normalized in normalized_paths:
                matched.append(source)
        return matched

    def status_snapshot(self, references=None):
        """Return canonical per-source vector status, not a global chunk count."""
        sources = self.resolve_sources(references)
        db = getattr(self.pm, "db_intelligence", None)
        indexed = []
        pending = []
        failed = []
        for source in sources:
            source_id = str(source.get("id") or "")
            status = (
                (db.get_stage_statuses(source_id).get("embeddings") or {})
                if db and source_id else {}
            )
            vector_count = (
                db.count_artifact_embeddings(source_id)
                if db and hasattr(db, "count_artifact_embeddings") else 0
            )
            if status.get("status") == "complete" and vector_count > 0:
                indexed.append(source_id)
            elif status.get("status") == "failed":
                failed.append(source_id)
            else:
                pending.append(source_id)
        total = len(sources)
        count = len(indexed)
        if total and count == total:
            message = f"Indexed {count}/{total} source(s)"
        elif total:
            message = f"Indexed {count}/{total} source(s)"
        else:
            message = "No project sources found"
        return {
            "is_indexed": bool(total and count == total),
            "indexed_sources": count,
            "total_sources": total,
            "pending_source_ids": pending,
            "failed_source_ids": failed,
            "message": message,
        }
