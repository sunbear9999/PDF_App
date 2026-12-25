"""Right-click → Send to Workspace on Intelligence Dock lists.

The graph is built off the Qt thread (``WorkspaceSendService`` on an
``ArtifactTaskRunner``) and arrives on the board through ``WorkspaceIntent.IMPORT_GRAPH``
with ontology types kept. Rows already on the board are focused instead of copied.
"""
from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QMenu

from core.events.domains.workspace_events import WorkspaceIntent, WorkspacePayload
from core.services.knowledge.workspace_send import WorkspaceSendService
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.icons import with_icon

SEND_VIEWS = {"entities", "claims", "artifacts", "graph"}
SENDABLE_TYPES = {"entity", "entity_mention", "argument_unit", "claim", "sentence"}


def send_runner(ctx, parent):
    """An ArtifactTaskRunner whose service is a WorkspaceSendService over the project's artifacts."""
    service = WorkspaceSendService(getattr(ctx, "artifact_service", None), getattr(ctx, "ontology_registry", None),
                                   getattr(ctx, "workspace_node_type_registry", None))
    proxy = SimpleNamespace(workspace_send=service if service.artifacts is not None else None,
                            bus=getattr(ctx, "bus", None))
    return ArtifactTaskRunner(proxy, parent, service_name="workspace_send")


def emit_graph(ctx, graph, workspace_id=None):
    bus = getattr(ctx, "bus", None)
    if bus is None or not (graph or {}).get("entities"):
        return False
    bus.workspace_action_requested.emit(WorkspaceIntent.IMPORT_GRAPH, WorkspacePayload(extra={
        "graph": graph, "registered_types": True, "workspace_id": workspace_id, "focus_existing": True}))
    return True


def boards(ctx):
    pm = getattr(ctx, "project_manager", None)
    try:
        return [(row["id"], row["name"]) for row in (pm.get_workspaces() if pm else []) or []]
    except Exception:
        return []


class SendToWorkspace(QObject):
    """Owns the runner and the menu for one list; ``rows`` returns the selected row dicts."""

    def __init__(self, ctx, owner, rows, status=None):
        super().__init__(owner)
        self.ctx, self.rows, self.status = ctx, rows, status or (lambda _text: None)
        self.runner = send_runner(ctx, self)
        self.runner.completed.connect(self._done)
        self.runner.failed.connect(lambda error: self.status(f"Could not send: {error}"))
        self._target = None

    def sendable(self):
        return [row for row in self.rows() or [] if row.get("artifact_type") in SENDABLE_TYPES]

    def send(self, with_evidence=False, workspace_id=None):
        rows = self.sendable()
        if not rows:
            self.status("Select entities, claims or mentions to send to the workspace.")
            return False
        self._target = workspace_id
        self.status("Sending to the workspace…")
        return self.runner.start("send_graph", rows=rows, with_evidence=with_evidence)

    def _done(self, _operation):
        graph = self.runner.result or {}
        if emit_graph(self.ctx, graph, self._target):
            count = len(graph.get("entities") or [])
            self.status(f"Sent {count} card{'s' if count != 1 else ''} to the workspace.")

    def add_to_menu(self, menu: QMenu):
        enabled = bool(self.sendable())
        send = with_icon(menu.addAction("Send to Workspace", lambda: self.send()), "send")
        evidence = with_icon(menu.addAction("Send with Evidence", lambda: self.send(with_evidence=True)), "send")
        for action in (send, evidence):
            action.setEnabled(enabled)
        choices = boards(self.ctx)
        if len(choices) > 1:
            sub = with_icon(menu.addMenu("Send to Board…"), "send")
            sub.setEnabled(enabled)
            for workspace_id, name in choices:
                sub.addAction(name, lambda w=workspace_id: self.send(workspace_id=w))
        return send, evidence


def attach_to_tree(ctx, tree, rows, status=None, extra_menu=None):
    """Give ``tree`` a context menu with the send actions (and ``extra_menu(menu)`` items)."""
    sender = SendToWorkspace(ctx, tree, rows, status)
    tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def show(position):
        menu = QMenu(tree)
        sender.add_to_menu(menu)
        if extra_menu is not None:
            extra_menu(menu)
        menu.exec(tree.viewport().mapToGlobal(position))
    tree.customContextMenuRequested.connect(show)
    return sender
