"""Add project sources to the board as Source cards.

Lists the project's documents (the same records the Intelligence dock shows: PDFs, EPUB,
DOCX, web pages, media …), searchable, several at once. Each becomes a Source card linked
to its document (``source_id``/``canonical_source_id``/``source_path``) through the normal
``IMPORT_GRAPH`` path, so a source already on the board is focused instead of copied.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List

from core.events.domains.workspace_events import WorkspaceIntent, WorkspacePayload
from core.models.ontology_model import EntityType as E
from gui.utils.window_fit import fit_to_screen

NO_SOURCES = ("This project has no sources yet. Add documents with Add Files; they then appear in the "
              "Intelligence dock and here.")


def project_sources(pm) -> List[Dict[str, Any]]:
    try:
        return [s for s in (pm.list_sources() if pm else []) if s.get("path") or s.get("title")]
    except Exception:
        return []


def display_name(source: Dict[str, Any]) -> str:
    meta = source.get("metadata") or {}
    title = source.get("title") or os.path.basename(source.get("path") or "") or "Untitled source"
    authors = meta.get("authors") or meta.get("author") or ""
    if isinstance(authors, list):
        authors = ", ".join(str(a) for a in authors[:3])
    year = meta.get("year") or ""
    extra = " — ".join(part for part in (str(authors)[:60], str(year)) if part)
    kind = source.get("source_type") or ""
    return f"{title[:80]}" + (f"  ·  {extra}" if extra else "") + (f"  [{kind}]" if kind else "")


def source_entity(source: Dict[str, Any]) -> Dict[str, Any]:
    """One IMPORT_GRAPH Source entity for a project source record."""
    meta = source.get("metadata") or {}
    title = source.get("title") or os.path.basename(source.get("path") or "") or "Untitled source"
    authors = meta.get("authors") or meta.get("author") or ""
    return {"id": f"source:{source['id']}", "type": E.SOURCE.value, "text": title[:120], "title": title,
            "authors": ", ".join(authors) if isinstance(authors, list) else str(authors or ""),
            "year": str(meta.get("year") or ""), "source_id": source["id"], "canonical_source_id": source["id"],
            "source_path": source.get("path") or "", "pdf_path": source.get("path") or "",
            "media_type": source.get("source_type") or "", "in_project": True}


def open_source_picker(view):
    from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QLabel, QLineEdit, QListWidget,
                                   QListWidgetItem, QVBoxLayout)
    from core.services.notifications import notify
    sources = project_sources(view._pm() if hasattr(view, "_pm") else None)
    if not sources:
        notify(NO_SOURCES, "info", key="workspace.add_source")
        return None
    dialog = QDialog(view)
    dialog.setWindowTitle("Add project sources to the board")
    dialog.resize(560, 480)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("Pick one or more sources. Each becomes a Source card linked to its document."))
    search = QLineEdit()
    search.setPlaceholderText("Filter by title, author or type…")
    layout.addWidget(search)
    listing = QListWidget()
    listing.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    layout.addWidget(listing, 1)

    def populate(text=""):
        listing.clear()
        for source in sources:
            name = display_name(source)
            if text and text.lower() not in name.lower():
                continue
            item = QListWidgetItem(name)
            item.setData(256, source)
            listing.addItem(item)
    populate()
    search.textChanged.connect(populate)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if fit_to_screen(dialog).exec() != QDialog.DialogCode.Accepted:
        return None
    entities = [source_entity(item.data(256)) for item in listing.selectedItems()]
    if entities:
        view.bus.workspace_action_requested.emit(WorkspaceIntent.IMPORT_GRAPH, WorkspacePayload(extra={
            "graph": {"entities": entities, "relations": []}, "registered_types": True, "focus_existing": True}))
    return entities
