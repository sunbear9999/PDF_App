"""How much is waiting in each review queue, for the Intelligence dock's Review button.

Counting a queue scans it, so this never holds the project locks across queues
(``manages_project_locks``): each statement takes the connection lock briefly
and a reviewer's saves interleave. Cancellation is checked between queues, and
counting stops once the total passes ``COUNT_CAP`` (shown as "99+"). Call off
the Qt thread (``ArtifactTaskRunner`` with ``service_name="review_summary_service"``).
"""
from __future__ import annotations

from typing import Any, Callable, Dict

COUNT_CAP = 99


class ReviewSummaryService:
    manages_project_locks = True
    cancellable_operations = ("review_counts",)

    def __init__(self, artifact_service: Any) -> None:
        self.artifact_service = artifact_service

    @property
    def project_manager(self):
        return getattr(self.artifact_service, "project_manager", None)

    @property
    def db(self):
        return getattr(self.artifact_service, "db", None)

    def review_counts(self, source_id: str = "", cancel_check: Callable[[], bool] = lambda: False) -> Dict[str, Any]:
        """``{"source_id", "total", "capped", "queues": [{"id", "label", "description", "count"}]}``;
        a queue left uncounted (cap reached or cancelled) has count None."""
        registry = getattr(self.artifact_service, "review_registry", None)
        queues, total, capped = [], 0, False
        for spec in registry.all() if registry else []:
            count = None
            if not capped and not cancel_check():
                count = int(self.artifact_service.count_review_queue(spec.id, source_id).get("remaining") or 0)
                total += count
                capped = total > COUNT_CAP
            queues.append({"id": spec.id, "label": spec.label, "description": spec.description, "count": count})
        return {"source_id": source_id or "", "total": total, "capped": capped, "queues": queues}
