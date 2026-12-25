"""Board health dialog: the deterministic checks of ``core.services.knowledge.board_health``.

Not an AI call (that is the separate "Find Weakpoints" text dialog). Rows are grouped by
check; **Focus** fades the rest of the board to the cards the issue is about and selects
its card, **Create to-do** adds it under *Evidence to find* in the To-do dock. The dialog
is non-modal so the board stays usable while it is open; **Refresh** re-runs the checks.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout)

from core.services.knowledge import board_health
from gui.workspace import argument_focus
from gui.icons import with_icon
from gui.utils.window_fit import fit_to_screen

ROW_ROLE = Qt.ItemDataRole.UserRole + 1


def _label(node) -> str:
    from gui.workspace.section_outline import card_text
    text = card_text(node)
    return text if len(text) <= 90 else text[:89] + "…"


def snapshot(view) -> Dict[str, List[Dict[str, Any]]]:
    """Plain dicts of the board as it is now, for the pure checks."""
    nodes = snapshot_nodes(view, getattr(view, "nodes", {}).values())
    relations = []
    for edge in getattr(view, "edges", []):
        source, dest = getattr(edge, "source_node", None), getattr(edge, "dest_node", None)
        if source is None or dest is None:
            continue
        relations.append({"source_id": source.node_id, "target_id": dest.node_id,
                          "relation_type": getattr(edge, "relation_type", ""),
                          "properties": dict(getattr(edge, "relation_properties", {}) or {})})
    return {"nodes": nodes, "relations": relations}


def run_checks(view) -> List[Dict[str, Any]]:
    board = snapshot(view)
    return board_health.check_board(board["nodes"], board["relations"])


def focus_issue(view, row: Dict[str, Any]) -> int:
    count = argument_focus.focus(view, row.get("focus_ids") or [row["node_id"]], "Board health")
    node = view.nodes.get(row["node_id"])
    if node is not None:
        view.scene_obj.clearSelection()
        node.setSelected(True)
        view.centerOn(node)
    return count


def todo_request(view, row: Dict[str, Any]) -> Dict[str, Any]:
    from gui.components.todo_requests import claim_request
    node = view.nodes.get(row["node_id"])
    todo = row.get("todo") or {}
    return claim_request(row["node_id"], row.get("label") or "", preset=todo.get("verb") or "Fix",
                         steps=todo.get("steps") or (), note=todo.get("note") or row.get("detail") or "",
                         path=getattr(node, "pdf_path", "") or "", source_id=getattr(node, "source_id", "") or "",
                         page=getattr(node, "page_num", None))


def create_todo(view, row: Dict[str, Any]) -> bool:
    ctx = getattr(view, "_ctx", None)
    if getattr(ctx, "todo_service", None) is None:
        return False
    from gui.components.todo_add import add_to_todo
    return bool(add_to_todo(ctx, todo_request(view, row), parent=view))


class BoardHealthDialog(QDialog):
    def __init__(self, view, parent=None):
        super().__init__(parent or view)
        self.view = view
        self.setWindowTitle("Board Health")
        self.resize(640, 480)
        layout = QVBoxLayout(self)
        self.header = QLabel()
        self.header.setWordWrap(True)
        layout.addWidget(self.header)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Card", "Why"])
        self.tree.setColumnWidth(0, 300)
        self.tree.itemDoubleClicked.connect(lambda *_: self.focus_selected())
        self.tree.currentItemChanged.connect(lambda *_: self._sync_buttons())
        layout.addWidget(self.tree)
        buttons = QHBoxLayout()
        self.btn_focus = QPushButton("Focus")
        self.btn_focus.setToolTip("Fade the rest of the board to the cards this issue is about. Esc on the board clears it.")
        self.btn_focus.clicked.connect(self.focus_selected)
        self.btn_todo = with_icon(QPushButton("Create to-do"), "todo")
        self.btn_todo.setToolTip("Add this issue under Evidence to find in the To-do dock, with steps.")
        self.btn_todo.clicked.connect(self.todo_selected)
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.clicked.connect(self.refresh)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        for button in (self.btn_focus, self.btn_todo, self.btn_refresh):
            buttons.addWidget(button)
        buttons.addStretch()
        buttons.addWidget(close)
        layout.addLayout(buttons)
        try:
            from gui.utils.dialog_helpers import style_dialog_with_theme
            from gui.workspace.type_pickers import _theme
            style_dialog_with_theme(self, _theme(view))
        except Exception:
            pass
        self.refresh()

    def refresh(self) -> None:
        if hasattr(self.view, "_refresh_graph_annotations"):
            self.view._refresh_graph_annotations()  # checks read the same metrics the cards show
        self.report = run_checks(self.view)
        self.tree.clear()
        total = board_health.issue_count(self.report)
        for group in self.report:
            if not group["issues"]:
                continue
            parent = QTreeWidgetItem([f"{group['title']} ({len(group['issues'])})", ""])
            parent.setFirstColumnSpanned(True)
            self.tree.addTopLevelItem(parent)
            for row in group["issues"]:
                child = QTreeWidgetItem([row["label"], row["detail"]])
                child.setData(0, ROW_ROLE, row)
                child.setToolTip(0, row["label"])
                child.setToolTip(1, row["detail"])
                parent.addChild(child)
            parent.setExpanded(True)
        self.header.setText("No issues found: every check passed." if not total else
                            f"<b>{total} issue(s)</b> on this board. Select one, then Focus or Create to-do.")
        self.btn_todo.setVisible(getattr(getattr(self.view, "_ctx", None), "todo_service", None) is not None)
        self._sync_buttons()

    def selected_row(self) -> Optional[Dict[str, Any]]:
        item = self.tree.currentItem()
        return item.data(0, ROW_ROLE) if item is not None else None

    def _sync_buttons(self) -> None:
        enabled = self.selected_row() is not None
        self.btn_focus.setEnabled(enabled)
        self.btn_todo.setEnabled(enabled)

    def focus_selected(self) -> None:
        row = self.selected_row()
        if row:
            focus_issue(self.view, row)

    def todo_selected(self) -> None:
        row = self.selected_row()
        if row:
            create_todo(self.view, row)


def open_board_health(view) -> BoardHealthDialog:
    dialog = getattr(view, "_board_health_dialog", None)
    if dialog is None:
        dialog = BoardHealthDialog(view)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda *_: setattr(view, "_board_health_dialog", None))
        view._board_health_dialog = dialog
    else:
        dialog.refresh()
    fit_to_screen(dialog).show()
    dialog.raise_()
    return dialog


def add_menu_items(menu, view, node) -> None:
    """Gap cards: one-click "Create to-do" with steps for the gap's kind."""
    from core.models.ontology_model import EntityType
    if getattr(node, "entity_type", "") != EntityType.GAP.value:
        return
    if getattr(getattr(view, "_ctx", None), "todo_service", None) is None:
        return
    row = board_health.gap_issue(snapshot_nodes(view, [node])[0])
    if not row:
        return
    action = with_icon(menu.addAction("Create To-do for This Gap"), "todo")
    action.setToolTip("Add the gap under Evidence to find, with steps for its kind.")
    action.triggered.connect(lambda _=False: create_todo(view, row))


def snapshot_nodes(view, nodes) -> List[Dict[str, Any]]:
    return [{"id": node.node_id, "entity_type": getattr(node, "entity_type", ""), "label": _label(node),
             "properties": dict(getattr(node, "entity_properties", {}) or {}),
             "metrics": (getattr(node, "entity_properties", {}) or {}).get("computed_metrics") or {},
             "state": dict(getattr(node, "entity_state", {}) or {})} for node in nodes]
