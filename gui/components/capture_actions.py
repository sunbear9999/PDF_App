"""What happens to a Data Select capture, from any source viewer.

A capture is a ``PdfDataSelectionResult`` (kind, PNG crop, provenance, context). The user
picks the actions in ``CaptureActionDialog``:

* **Save as a chart card**: the crop is stored with ``media_asset_service`` and placed on the
  open board (or board 1 when no board is open) as a Chart card with its source and page/time.
* **Approximate the data**: the prompt-managed chart-analysis workflow runs on a local vision
  model; the estimated table opens in the Data Dock and is also kept on the card.
* **Send the table**: only when table cells were read from the PDF text layer.

The Data Dock is opened only when the result belongs there, never just because a region
was selected.
"""
from __future__ import annotations

import os
import uuid

from PySide6.QtWidgets import QApplication, QDialog

from core.events.domains.data_dock_events import (
    DataDockEvent, DataDockEventPayload, DataDockIntent, DataDockPayload,
)
from core.models.ontology_model import EntityType
from core.models.workspace_models import NodeModel, WorkspaceModel
from gui.components.dialogs.capture_action_dialog import (
    ACTION_APPROXIMATE, ACTION_SAVE, ACTION_TABLE, CaptureActionDialog,
)

CARD_W, CARD_H = 460, 300
CHART_COLOR = "#6d28d9"
_RUNNERS: set = set()   # keeps running vision workflows alive until they finish


def _notify(message, level="info"):
    from core.services.notifications import notify
    notify(message, level, source="data_select")


def vision_model(ctx) -> str:
    """The vision-capable model to use, or "" when none is installed."""
    preferred = ""
    roles = getattr(ctx, "model_role_service", None)
    if roles:
        try:
            preferred = roles.resolve_role("vision_model") or ""
        except Exception:
            preferred = ""
    if not preferred and hasattr(ctx, "get_active_ai_model"):
        try:
            preferred = ctx.get_active_ai_model() or ""
        except Exception:
            preferred = ""
    llm = getattr(ctx, "llm_manager", None)
    try:
        return (llm.find_model_with_capability("vision", preferred) or "") if llm else ""
    except Exception:
        return ""


def handle_capture(ctx, selection, parent=None):
    """Ask what to do with ``selection`` and do it; returns the chosen actions (empty on Cancel)."""
    model = vision_model(ctx)
    dialog = CaptureActionDialog(selection, model, parent=parent, theme=_theme(ctx, parent), app_context=ctx)
    manager = getattr(ctx, "dialog_manager", None)
    result = manager.exec_modal(dialog) if manager else dialog.exec()
    if result != QDialog.DialogCode.Accepted:
        return set()
    chosen = dialog.chosen()
    run_actions(ctx, selection, chosen, model)
    return chosen


def run_actions(ctx, selection, actions, model=""):
    node = asset_id = None
    if ACTION_TABLE in actions:
        send_table(ctx, selection)
    if ACTION_SAVE in actions:
        try:
            node, asset_id = save_chart_card(ctx, selection)
        except Exception as exc:
            _notify(f"Could not save the chart card: {exc}", "error")
    if ACTION_APPROXIMATE in actions and model:
        approximate(ctx, selection, model, asset_id or "", node)
    return node


# ── Data Dock ───────────────────────────────────────────────────────────────

def _open_data_dock(ctx):
    docks = getattr(ctx, "dock_manager", None)
    if docks is not None:
        try:
            docks.spawn("data_dock")
        except Exception:
            pass


def send_table(ctx, selection):
    _open_data_dock(ctx)
    ctx.bus.data_dock_action_requested.emit(DataDockIntent.LOAD_SELECTION, DataDockPayload(selection=selection))


# ── Chart card ──────────────────────────────────────────────────────────────

def _source_name(selection) -> str:
    prov = selection.provenance
    title = (selection.context or {}).get("source_title")
    return title or os.path.basename(prov.source_path or prov.pdf_path or "") or "source"


def where_label(selection) -> str:
    """"p. 4", "at 1:23" or "" for the card title and the status line."""
    seconds = (selection.context or {}).get("timestamp")
    if seconds is not None:
        seconds = int(max(0, float(seconds)))
        return f"at {seconds // 60}:{seconds % 60:02d}"
    page = selection.provenance.page_number
    return f"p. {page + 1}" if page is not None else ""


def card_title(selection) -> str:
    where = where_label(selection)
    return f"Chart — {_source_name(selection)}" + (f", {where}" if where else "")


def _source_record(ctx, path):
    pm = getattr(ctx, "project_manager", None)
    try:
        return (pm.get_source_record_by_path(path) if pm and path else None) or {}
    except Exception:
        return {}


def card_properties(ctx, selection, asset_id: str) -> dict:
    prov = selection.provenance
    path = prov.source_path or prov.pdf_path or ""
    source = _source_record(ctx, path)
    title = card_title(selection)
    props = {
        "title": title, "text": title, "note_text": title, "caption": title,
        "preview_text": f"Chart captured from {_source_name(selection)}",
        "media_type": (selection.image_mime_type or "image/png").split("/")[-1],
        "source_id": source.get("id") or prov.source_id or "",
        "canonical_source_id": source.get("id") or prov.source_id or "",
        "source_title": source.get("title") or _source_name(selection),
        "source_path": path, "source_type": prov.source_type or "",
        "data_dock": {"raw_chart": {"asset_id": asset_id, "mime_type": selection.image_mime_type},
                      "provenance": prov.to_dict()},
    }
    timestamp = (selection.context or {}).get("timestamp")
    if timestamp is not None:
        props["timestamp"] = float(timestamp)
    registry = getattr(ctx, "ontology_registry", None)
    blueprint = registry.get_entity_blueprint(EntityType.CHART.value) if registry else None
    return blueprint.build_default_properties(props) if blueprint else props


def open_board():
    """The visible workspace board, if one exists."""
    from gui.workspace.workspace_view import WorkspaceView
    for widget in QApplication.allWidgets():
        if isinstance(widget, WorkspaceView):
            return widget
    return None


def save_chart_card(ctx, selection):
    """Store the crop and add a Chart card; returns (NodeModel, asset_id)."""
    assets = getattr(ctx, "media_asset_service", None)
    if assets is None:
        raise RuntimeError("Picture storage is unavailable; open a project first.")
    asset_id = assets.save(selection.image_data, selection.image_mime_type,
                           {"kind": "data_select_crop", "provenance": selection.provenance.to_dict(),
                            "context": dict(selection.context or {})})
    board = open_board()
    workspace_id = int(getattr(board, "current_workspace_id", 0) or 1) if board else 1
    x, y = 80.0, 80.0
    if board is not None:
        centre = board.mapToScene(board.viewport().rect().center())
        x, y = centre.x() - CARD_W / 2, centre.y() - CARD_H / 2
        board.save_state_for_undo()
    prov = selection.provenance
    props = card_properties(ctx, selection, asset_id)
    node = NodeModel(
        id=f"chart_{uuid.uuid4()}", quote="", note=props["title"], color=CHART_COLOR, is_custom=True,
        x=x, y=y, width=CARD_W, height=CARD_H, workspace_id=workspace_id,
        pdf_path=prov.pdf_path or prov.source_path, page_num=prov.page_number,
        source_id=props.get("source_id") or None,
        node_type_id="workspace.node.chart", entity_type=EntityType.CHART.value,
        entity_properties=props,
        entity_state={"is_verified": True, "ai_generated": False, "origin": "human"},
    )
    ctx.workspace_service.sync_delta(WorkspaceModel(workspace_id=workspace_id, nodes=[node]))
    ctx.bus.data_dock_state_changed.emit(
        DataDockEvent.RAW_CHART_NODE_CREATED, DataDockEventPayload(node_id=node.id, changes={"asset_id": asset_id}))
    where = "the workspace" if board is not None else "workspace board 1"
    _notify(f"Chart card added to {where}.")
    return node, asset_id


def attach_estimate(ctx, node, state):
    """Keep the approximated table on the card, without moving a card the user has moved."""
    snapshot = state.to_dict()
    board = open_board()
    live = board.nodes.get(node.id) if board is not None else None
    if live is not None:
        dock = dict(live.entity_properties.get("data_dock") or {})
        dock.update({"snapshot": snapshot, "estimated": True})
        live.entity_properties["data_dock"] = dock
        board._mark_workspace_dirty(autosave=True)
        return
    dock = dict(node.entity_properties.get("data_dock") or {})
    dock.update({"snapshot": snapshot, "estimated": True})
    node.entity_properties["data_dock"] = dock
    ctx.workspace_service.sync_delta(WorkspaceModel(workspace_id=node.workspace_id, nodes=[node]))


# ── Vision approximation ────────────────────────────────────────────────────

def approximate(ctx, selection, model, asset_id="", node=None):
    registry = getattr(ctx, "data_provider_registry", None)
    providers = registry.chart_analysis_providers() if registry else []
    if not providers:
        _notify("No chart-analysis workflow is registered.", "warning")
        return None
    service = ctx.pdf_data_selection_service
    blueprint = providers[0].build_blueprint({"selection": selection, "model": model})
    try:
        service.validate_prompt_managed_blueprint(blueprint)
    except Exception as exc:
        _notify(f"Invalid vision workflow: {exc}", "error")
        return None
    bus = ctx.bus
    bus.data_dock_state_changed.emit(DataDockEvent.CHART_ANALYSIS_STARTED, DataDockEventPayload(
        changes={"model": model, "provenance": selection.provenance.to_dict()}))
    workflow = ctx.workflow_runner_service
    runner = workflow.prepare_runner(blueprint, {"selected_model": model,
                                                 "selection_images": selection.workflow_images()})
    _RUNNERS.add(runner)

    def completed(final_state):
        try:
            state = service.grid_from_chart_analysis(
                final_state.get("chart_analysis_result"), selection.provenance,
                trace_id=getattr(runner, "trace_id", "") or "", model=model, source_asset_id=asset_id)
        except Exception as exc:
            failed(exc)
            return
        ctx.data_dock_service._track(state)
        if node is not None:
            try:
                attach_estimate(ctx, node, state)
            except Exception:
                pass
        _open_data_dock(ctx)
        bus.data_dock_action_requested.emit(DataDockIntent.LOAD_DATASET, DataDockPayload(
            dataset_id=state.dataset_id, dataset_state=state))
        bus.data_dock_state_changed.emit(DataDockEvent.CHART_ANALYSIS_COMPLETED, DataDockEventPayload(
            dataset_id=state.dataset_id, dataset_state=state))
        _notify("Approximate chart data is in the Data Dock (estimated values are amber).")

    def failed(error):
        bus.data_dock_state_changed.emit(DataDockEvent.CHART_ANALYSIS_FAILED,
                                         DataDockEventPayload(changes={"error": str(error)}))
        _notify(f"Chart approximation failed: {error}", "error")

    runner.action_complete.connect(completed)
    runner.error.connect(failed)
    runner.finished.connect(lambda r=runner: _RUNNERS.discard(r))
    workflow.start_runner(runner, is_express=True, job_name=blueprint.name, job_type="Vision")
    _notify(f"Reading the chart with {model}…")
    return runner


def _theme(ctx, parent):
    theme = getattr(parent, "_theme", None) or getattr(parent, "theme", None)
    if isinstance(theme, dict):
        return theme
    manager = getattr(ctx, "theme_manager", None)
    try:
        return manager.get_theme() if manager else {}
    except Exception:
        return {}
