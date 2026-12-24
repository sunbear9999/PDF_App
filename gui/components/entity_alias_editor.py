"""Open the alias editor for an entity, or add one alias to it, off the Qt thread.

Shared by the reading view's selection menu and the Intelligence dock. Reads and
writes go through ``UserEntityService`` (``entity_aliases`` / ``set_entity_aliases``
/ ``add_entity_alias``) on one runner; results are reported through ``report``.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject

from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.components.dialogs.entity_aliases_dialog import EntityAliasesDialog


class EntityAliasEditor(QObject):
    def __init__(self, ctx, owner, report: Callable[[str], None]) -> None:
        super().__init__(owner)
        self.ctx, self.owner, self._report = ctx, owner, report
        self._runner = ArtifactTaskRunner(ctx, self, service_name="user_entity_service")
        self._runner.completed.connect(self._done)
        self._runner.failed.connect(report)

    @property
    def available(self) -> bool:
        return getattr(self.ctx, "user_entity_service", None) is not None

    def edit(self, artifact_id: str) -> None:
        if not self._ready():
            return
        self._runner.start("entity_aliases", artifact_id=artifact_id)

    def add(self, artifact_id: str, alias: str) -> None:
        if self._ready():
            self._runner.start("add_entity_alias", artifact_id=artifact_id, alias=alias)

    def _ready(self) -> bool:
        if not self.available:
            self._report("Aliases need an open project.")
            return False
        if self._runner.busy:
            self._report("Still saving the last alias change…")
            return False
        return True

    def _done(self, operation: str) -> None:
        result, self._runner.result = self._runner.result or {}, None
        if operation == "entity_aliases":
            self._open(result)
            return
        aliases = ", ".join(f"“{a}”" for a in result.get("aliases") or []) or "none"
        sources = int(result.get("sources") or 0)
        message = (f"Aliases of “{result.get('name', '')}”: {aliases}. Reprocessing {sources} "
                   f"source{'' if sources == 1 else 's'} to find them.")
        service = getattr(self.ctx, "notification_service", None)
        if service is None or not service.notify(message, "success"):
            self._report(message)

    def _open(self, info) -> None:
        manager = getattr(self.ctx, "dialog_manager", None)
        if manager is None:
            self._report("The alias editor is not available.")
            return
        save = lambda aliases, identity=info["artifact_id"]: self._runner.start(
            "set_entity_aliases", artifact_id=identity, aliases=aliases)
        window = self.owner.window() if hasattr(self.owner, "window") else None
        manager.show(EntityAliasesDialog, key=f"entity_aliases:{info['artifact_id']}", singleton=True,
                     factory=lambda: EntityAliasesDialog(info, save, window))

    def shutdown(self) -> None:
        self._runner.shutdown()
