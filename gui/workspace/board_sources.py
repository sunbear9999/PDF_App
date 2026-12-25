"""Put sources and images on the board: the "Add source…" button, image drops, Convert to Benchmark.

An image (PNG/JPG/…) is added as a project source first, through the normal Add Files
path (``SourceIntent.ADD_FILES``), so its provenance is canonical. It then becomes a Chart
card with ``media_type``, ``image_ref`` (thumbnail), caption and a source chip. "Convert to
Benchmark" changes that card's type and pre-fills the metric from the caption.
"""
from __future__ import annotations

import os
import uuid

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QFileDialog, QMenu

from core.models.ontology_model import EntityType as E
from gui.icons import with_icon

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
CARD_W, CARD_H = 300, 210
DROP_SPACING = 24


def is_image(path) -> bool:
    return os.path.splitext(str(path or ""))[1].lower() in IMAGE_EXTENSIONS


def ensure_source(ctx, path):
    """The project source record for ``path``, adding it through the normal path if needed."""
    pm = getattr(ctx, "project_manager", None)
    if pm is None or not getattr(pm, "project_filepath", None):
        return None
    record = pm.get_source_record_by_path(path)
    if record:
        return record
    from core.events.domains.document_events import SourceIntent, SourcePayload
    ctx.bus.source_action_requested.emit(SourceIntent.ADD_FILES, SourcePayload(paths=[path]))
    return pm.get_source_record_by_path(path)


def image_card_properties(registry, path, source):
    caption = os.path.splitext(os.path.basename(path))[0].replace("_", " ").strip()
    source = source or {}
    blueprint = registry.get_entity_blueprint(E.CHART.value)
    return blueprint.build_default_properties({
        "text": caption, "title": caption, "caption": caption, "image_ref": path,
        "media_type": os.path.splitext(path)[1].lower().lstrip(".") or "image",
        "source_id": source.get("id") or "", "canonical_source_id": source.get("id") or "",
        "source_title": source.get("title") or caption, "pdf_path": path})


def add_image_card(view, path, position=None):
    """One undoable Chart card for an image file; returns the node, or None."""
    from gui.workspace.workspace_items import Node
    if not is_image(path) or not os.path.isfile(path):
        return None
    ctx = view._ctx
    registry = getattr(ctx, "ontology_registry", None)
    source = ensure_source(ctx, path)
    props = image_card_properties(registry, path, source)
    view.save_state_for_undo()
    node = Node(f"custom_{uuid.uuid4()}", quote="", note=props["caption"], color="#30424d", is_custom=True,
                width=CARD_W, height=CARD_H, pdf_path=path, node_type_id="workspace.node.text",
                node_type_registry=view.workspace_node_types, action_registry=getattr(view, "workspace_actions", None),
                ontology_registry=registry, entity_type=E.CHART.value, source_id=props["source_id"] or None,
                entity_properties=props,
                entity_state={"is_verified": True, "ai_generated": False, "origin": "human"},
                media_asset_service=getattr(ctx, "media_asset_service", None),
                data_provider_registry=getattr(ctx, "data_provider_registry", None))
    view.scene_obj.addItem(node)
    node.setPos(position if position is not None else view.mapToScene(view.viewport().rect().center()))
    view.nodes[node.node_id] = node
    node.refresh_layout()
    view._similarity_signature = None
    view._refresh_graph_annotations()
    view._mark_workspace_dirty(autosave=True)
    return node


def add_dropped_files(view, paths, scene_pos):
    """Images become Chart cards stacked from the drop point; returns how many were added."""
    added = 0
    for path in paths:
        if add_image_card(view, path, QPointF(scene_pos.x(), scene_pos.y() + added * (CARD_H + DROP_SPACING))):
            added += 1
    return added


def dropped_image_paths(mime) -> list:
    if mime is None or not mime.hasUrls():
        return []
    return [url.toLocalFile() for url in mime.urls() if url.isLocalFile() and is_image(url.toLocalFile())]


def convert_to_benchmark(view, node):
    """Chart (image) → Benchmark, keeping the image and source; the caption pre-fills Metric."""
    from gui.workspace.node_type_change import apply_node_type
    caption = (node.entity_properties or {}).get("caption") or (node.entity_properties or {}).get("text") or ""
    if not apply_node_type(view, node, E.BENCHMARK.value):
        return False
    props = node.entity_properties
    if not props.get("metric"):
        props["metric"] = caption
    node.refresh_layout()
    view._mark_workspace_dirty(autosave=True)
    return True


def open_add_source_menu(view, anchor=None):
    """The toolbar menu: a project source, or an image file."""
    from gui.workspace.source_picker import open_source_picker
    menu = QMenu(view)
    with_icon(menu.addAction("Project source…"), "pin").triggered.connect(lambda: open_source_picker(view))
    with_icon(menu.addAction("Image file (PNG, JPG)…"), "image").triggered.connect(lambda: pick_images(view))
    position = anchor.mapToGlobal(anchor.rect().bottomLeft()) if anchor is not None else None
    if position is not None:
        menu.exec(position)
    else:
        menu.exec()


def pick_images(view):
    paths, _ = QFileDialog.getOpenFileNames(view, "Add images to the board", "",
                                            "Images (" + " ".join("*" + ext for ext in sorted(IMAGE_EXTENSIONS)) + ")")
    if paths:
        add_dropped_files(view, paths, view.mapToScene(view.viewport().rect().center()))


def add_menu_items(menu, view, node):
    if getattr(node, "entity_type", "") == E.CHART.value and (node.entity_properties or {}).get("image_ref"):
        with_icon(menu.addAction("Convert to Benchmark"), "measure").triggered.connect(lambda: convert_to_benchmark(view, node))
