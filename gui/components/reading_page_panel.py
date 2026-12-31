""""On this page": the names, citations, notes and cross-references on the page being read.

Follows ``GuiEvent.READING_POSITION_CHANGED`` and reads the page through
``DocumentLinkService.page_links`` (one page, off Qt, the same verified links the
viewer underlines). Hovering a row marks it on the page; activating it opens the
entity in People & Places or goes to the note, reference or cited source.
Nothing is read while the panel is collapsed or hidden.
"""
from __future__ import annotations

from typing import Any, Dict, List

from PySide6.QtCore import QModelIndex, Qt, QTimer, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QMenu, QToolButton, QTreeView, QVBoxLayout, QWidget

from core.events.domains.gui_events import GuiEvent, GuiIntent, ReadingPositionPayload
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.icons import with_icon

LOAD_DELAY_MS = 250
CHANGE_QUIET_MS = 1500
HOVER_DELAY_MS = 120
PREVIEW_CHARS = 70
TOOLTIP_CHARS = 400
ROW = Qt.ItemDataRole.UserRole
# (kind, symbol, group title); kinds not listed (plugin links) go under "Other links".
GROUPS = (("entity", "user", "Names"), ("citation", "books", "Citations"), ("note", "note", "Notes"),
          ("xref", "then", "Cross-references"), ("toc", "contents", "Contents links"), ("other", "link", "Other links"))
EMPTY_NO_PAGE = "Open a PDF: the names, citations and notes on the page you are reading appear here."
EMPTY_NOT_PDF = "Page details are shown for PDFs in page view. The tabs below still follow this source."
EMPTY_PAGE = "Nothing linked on this page yet. Run Entities and Citations for this source (⋯ → Processing)."


def page_groups(hits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Hits grouped by kind in GROUPS order; an entity appears once with all its spots on the page."""
    known = {kind for kind, _, _ in GROUPS}
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for hit in hits:
        kind = hit.get("kind") if hit.get("kind") in known else "other"
        rows = groups.setdefault(kind, [])
        same = next((r for r in rows if kind == "entity" and r["target_artifact_id"] == hit.get("target_artifact_id")), None)
        if same is not None:
            same["count"] += 1
            same["rects"] = same["rects"] + list(hit.get("rects") or [])
            continue
        rows.append({**hit, "kind": kind, "count": 1, "rects": list(hit.get("rects") or [])})
    result = []
    for kind, symbol, title in GROUPS:
        rows = groups.get(kind) or []
        if rows:
            rows.sort(key=lambda r: (not r.get("research_focus"), -r["count"], str(r.get("label") or "").casefold())
                      if kind == "entity"
                      else (min((rect[1] for rect in r["rects"]), default=0), min((rect[0] for rect in r["rects"]), default=0)))
            result.append({"kind": kind, "symbol": symbol, "title": title, "rows": rows})
    return result


def row_text(row: Dict[str, Any]) -> str:
    label = str(row.get("label") or "").strip() or "Link"
    if row["kind"] == "entity":
        return label + (f"  ×{row['count']}" if row["count"] > 1 else "")
    preview = " ".join(str(row.get("preview_text") or "").split())
    if preview and preview.casefold() != label.casefold():
        label += " — " + (preview[:PREVIEW_CHARS] + "…" if len(preview) > PREVIEW_CHARS else preview)
    return label


class ReadingPagePanel(QWidget):
    entity_requested = Signal(str, str)        # canonical entity id, name
    inspect_requested = Signal(str)            # artifact id

    def __init__(self, ctx, parent=None, collapsible: bool = True) -> None:
        super().__init__(parent)
        self.ctx, self.path, self.page, self.page_count = ctx, "", -1, 0
        self.collapsible = collapsible          # False when it is a tab of its own
        self.rows: List[Dict[str, Any]] = []
        self._request, self._hover_row = None, None
        self._build()
        self.runner = ArtifactTaskRunner(ctx, self, service_name="document_link_service")
        self.runner.completed.connect(self._loaded)
        self.runner.failed.connect(self._failed)
        self.load_timer = self._timer(LOAD_DELAY_MS, self._load)
        self.change_timer = self._timer(CHANGE_QUIET_MS, self._load)
        self.hover_timer = self._timer(HOVER_DELAY_MS, self._show_hovered)
        bus = getattr(ctx, "bus", None)
        self._connections = []
        for name, slot in (("gui_action_requested", self._on_gui), ("source_switched", self._on_switched),
                           ("intelligence_state_changed", self._on_intelligence_changed),
                           ("project_clearing_started", self.clear)):
            signal = getattr(bus, name, None)
            if signal is not None:
                signal.connect(slot)
                self._connections.append((signal, slot))
        self._show_empty(EMPTY_NO_PAGE)

    def _timer(self, interval, slot):
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(interval)
        timer.timeout.connect(slot)
        return timer

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        header = QHBoxLayout()
        self.toggle = QToolButton(self)
        self.toggle.setCheckable(True)
        self.toggle.setChecked(True)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow)
        self.toggle.setText("On this page")
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setAutoRaise(True)
        self.toggle.setAccessibleName("On this page")
        self.toggle.setToolTip("Show or hide what is on the page you are reading.")
        self.toggle.toggled.connect(self.set_expanded)
        self.toggle.setVisible(self.collapsible)
        header.addWidget(self.toggle)
        self.where = QLabel("", self)
        self.where.setObjectName("readingPageWhere")
        self.where.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        header.addWidget(self.where, 1)
        layout.addLayout(header)
        self.body = QWidget(self)
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        self.hint = QLabel("", self.body)
        self.hint.setWordWrap(True)
        self.hint.setObjectName("readingPageHint")
        body.addWidget(self.hint)
        self.model = QStandardItemModel(self)
        self.tree = QTreeView(self.body)
        self.tree.setModel(self.model)
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setMouseTracking(True)
        self.tree.setEditTriggers(QTreeView.EditTrigger.NoEditTriggers)
        self.tree.setAccessibleName("Items on this page")
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.entered.connect(self._hovered)
        self.tree.clicked.connect(lambda index: self._spot(index, scroll=True))
        self.tree.activated.connect(self._activate)
        self.tree.customContextMenuRequested.connect(self._menu)
        body.addWidget(self.tree, 1)
        layout.addWidget(self.body, 1)

    # ------------------------------------------------------------- following

    def _on_gui(self, event, payload) -> None:
        if event != GuiEvent.READING_POSITION_CHANGED:
            return
        if (payload.source_path, payload.page) == (self.path, self.page) and self.rows:
            return
        self.path, self.page, self.page_count = payload.source_path, payload.page, payload.page_count
        self._update_where()
        self.load_timer.start()

    def _on_switched(self, _event, payload) -> None:
        if (getattr(payload, "source_type", "") or "pdf") != "pdf":
            self.path, self.page = "", -1
            self.model.clear()
            self.rows = []
            self.where.setText("")
            self._show_empty(EMPTY_NOT_PDF)

    def _on_intelligence_changed(self, _event, _payload) -> None:
        self.change_timer.start()

    def set_expanded(self, expanded: bool) -> None:
        self.toggle.setChecked(expanded)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.body.setVisible(expanded)
        if expanded:
            self.load_timer.start()

    def toggle_expanded(self) -> None:
        self.set_expanded(not self.toggle.isChecked())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.load_timer.start()      # positions that arrived while hidden were not read

    def _load(self) -> None:
        if not self.path or self.page < 0 or not self.isVisible() or not self.toggle.isChecked():
            return
        if self._request == (self.path, self.page) and self.runner.busy:
            return
        self._request = (self.path, self.page)
        self.where.setText(f"{self._where_text()} · reading…")
        self.runner.start("page_links", source_path=self.path, page_indices=[self.page], entities=True)

    def _loaded(self, _operation) -> None:
        hits, self.runner.result = self.runner.result or [], None
        if self._request != (self.path, self.page):
            self.load_timer.start()          # the reader moved on while this page was read
            return
        self._fill(page_groups([hit for hit in hits if hit.get("page") == self.page]))

    def _failed(self, error: str) -> None:
        self._show_empty(f"Could not read this page's links: {error}")

    def clear(self, *_args) -> None:
        self.runner.cancel()
        self.path, self.page, self.rows, self._request = "", -1, [], None
        self.model.clear()
        self.where.setText("")
        self._show_empty(EMPTY_NO_PAGE)

    # ---------------------------------------------------------------- display

    def _where_text(self) -> str:
        name = self.path.replace("\\", "/").rsplit("/", 1)[-1]
        page = f"p. {self.page + 1}" + (f" of {self.page_count}" if self.page_count else "")
        return f"{page} · {name}" if name else page

    def _update_where(self) -> None:
        self.where.setText(self._where_text())
        self.where.setToolTip(self.path)

    def _fill(self, groups: List[Dict[str, Any]]) -> None:
        self.model.clear()
        self.rows = []
        counts = []
        for group in groups:
            parent = with_icon(QStandardItem(f"{group['title']} ({len(group['rows'])})"), group["symbol"])
            font = parent.font()
            font.setBold(True)
            parent.setFont(font)
            parent.setSelectable(False)
            for row in group["rows"]:
                item = QStandardItem(row_text(row))
                if row.get("research_focus"):
                    with_icon(item, "focus")
                preview = str(row.get("preview_text") or "").strip()
                item.setToolTip(preview[:TOOLTIP_CHARS] or row_text(row))
                item.setData(len(self.rows), ROW)
                self.rows.append(row)
                parent.appendRow(item)
            self.model.appendRow(parent)
            counts.append(f"{len(group['rows'])} {group['title'].lower()}")
        self.tree.expandAll()
        self._update_where()
        self.where.setText(self._where_text() + (" · " + ", ".join(counts) if counts else ""))
        if groups:
            self.hint.hide()
            self.tree.show()
        else:
            self._show_empty(EMPTY_PAGE)

    def _show_empty(self, text: str) -> None:
        self.hint.setText(text)
        self.hint.show()
        self.tree.hide()

    # ---------------------------------------------------------------- actions

    def _row(self, index: QModelIndex):
        position = index.data(ROW) if index.isValid() else None
        return self.rows[position] if isinstance(position, int) and 0 <= position < len(self.rows) else None

    def _hovered(self, index: QModelIndex) -> None:
        self._hover_row = self._row(index)
        self.hover_timer.start()

    def _show_hovered(self) -> None:
        if self._hover_row is not None and self.tree.underMouse():
            self._emit_spot(self._hover_row["page"], self._hover_row["rects"], scroll=False)

    def _spot(self, index: QModelIndex, *, scroll: bool) -> None:
        row = self._row(index)
        if row is not None:
            self._emit_spot(row["page"], row["rects"], scroll=scroll)

    def _emit_spot(self, page, rects, *, scroll: bool) -> None:
        bus = getattr(self.ctx, "bus", None)
        if bus is not None and self.path:
            bus.gui_action_requested.emit(GuiIntent.SHOW_READING_SPOT,
                                          ReadingPositionPayload.spot(self.path, page, rects, scroll=scroll))

    def primary_label(self, row: Dict[str, Any]) -> str:
        if row["kind"] == "entity":
            return "Open in People & Places"
        if row.get("target_source_id"):
            return "Open the cited source"
        return {"note": "Go to the note", "citation": "Go to the reference", "toc": "Go to the heading"}.get(
            row["kind"], "Go to the target")

    def _activate(self, index: QModelIndex) -> None:
        row = self._row(index)
        if row is not None:
            self.open_row(row)

    def open_row(self, row: Dict[str, Any]) -> None:
        if row["kind"] == "entity":
            self.entity_requested.emit(row.get("target_artifact_id") or "", str(row.get("label") or "").rsplit(" (", 1)[0])
        elif row.get("target_source_id"):
            from gui.components.artifact_source_navigator import ArtifactSourceNavigator
            if getattr(self, "_navigator", None) is None:
                self._navigator = ArtifactSourceNavigator(self.ctx, self.where.setText, self)
            self._navigator.navigate(row.get("target_artifact_id") or "")
        elif row.get("target_page") is not None:
            self._emit_spot(row["target_page"], row.get("target_rects") or [], scroll=True)

    def _menu(self, point) -> None:
        row = self._row(self.tree.indexAt(point))
        if row is None:
            return
        menu = QMenu(self.tree)
        menu.addAction(self.primary_label(row)).triggered.connect(lambda: self.open_row(row))
        menu.addAction("Show on this page").triggered.connect(
            lambda: self._emit_spot(row["page"], row["rects"], scroll=True))
        if row.get("target_artifact_id"):
            menu.addAction("Inspect…").triggered.connect(lambda: self.inspect_requested.emit(row["target_artifact_id"]))
        menu.addAction("Copy text").triggered.connect(
            lambda: QApplication.clipboard().setText(str(row.get("preview_text") or row.get("label") or "")))
        menu.exec(self.tree.viewport().mapToGlobal(point))

    def shutdown(self) -> None:
        for timer in (self.load_timer, self.change_timer, self.hover_timer):
            timer.stop()
        for signal, slot in self._connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._connections = []
        self.runner.shutdown()
