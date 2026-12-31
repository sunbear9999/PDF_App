"""Workspace toolbar tools: 🔗 Connect, 🩺 Health and 🔎 Find Evidence (``evidence_finder``).

Kept out of ``workspace_view.py``: ``install`` adds the buttons and binds their actions;
the view forwards mouse and Esc events through ``mouse_press`` / ``mouse_move`` /
``mouse_release`` / ``escape``. Each action has a KeySpec in
``gui/managers/workspace_notes_key_specs.py``.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from gui.workspace import argument_focus, card_verification
from gui.workspace.connect_tool import ConnectTool
from gui.icons import with_icon


class BoardTools:
    def __init__(self, view):
        self.view = view
        self.connect = ConnectTool.for_view(view)

    @classmethod
    def for_view(cls, view) -> "BoardTools":
        tools = getattr(view, "_board_tools", None)
        if tools is None:
            tools = cls(view)
            view._board_tools = tools
        return tools

    # Bound methods: bind_artifact_action keeps only a weak reference to them.
    def toggle_connect(self) -> None:
        self.connect.toggle()

    def open_health(self) -> None:
        from gui.workspace.board_health_dialog import open_board_health
        open_board_health(self.view)

    def clear_focus(self) -> None:
        argument_focus.clear(self.view)

    def show_argument_tree(self) -> None:
        selected = [item for item in self.view.scene_obj.selectedItems() if item in self.view.nodes.values()]
        if selected:
            argument_focus.show_tree(self.view, selected[0])

    def verify_selected(self) -> None:
        card_verification.verify(self.view, self.view._selected_nodes())


def install(view, layout, button_style: str) -> BoardTools:
    """Add the buttons to ``layout`` (the toolbar row) and bind their actions."""
    from gui.components.artifact_actions import bind_artifact_action
    tools = BoardTools.for_view(view)
    ctx = getattr(view, "_ctx", None)
    connect = with_icon(QPushButton("Connect"), "link")
    connect.setCheckable(True)
    connect.setStyleSheet(button_style)
    connect.clicked.connect(lambda _=False: tools.connect.set_enabled(connect.isChecked()))
    bind_artifact_action(ctx, view, "workspace.connect_tool", "Connect Tool", tools.toggle_connect,
                         "toolbar:workspace", widget=connect)
    tools.connect.button = connect
    layout.addWidget(connect)
    health = with_icon(QPushButton("Health"), "health")
    health.setStyleSheet(button_style)
    health.clicked.connect(lambda _=False: tools.open_health())
    bind_artifact_action(ctx, view, "workspace.board_health", "Board Health", tools.open_health,
                         "toolbar:workspace", widget=health)
    layout.addWidget(health)
    from gui.workspace import evidence_finder
    evidence_finder.install(view, layout, button_style)
    bind_artifact_action(ctx, view, "workspace.argument_tree", "Show Argument Tree", tools.show_argument_tree,
                         "toolbar:workspace")
    bind_artifact_action(ctx, view, "workspace.clear_focus", "Show Whole Board", tools.clear_focus,
                         "toolbar:workspace")
    bind_artifact_action(ctx, view, card_verification.ACTION_ID, "Mark Cards as Verified", tools.verify_selected,
                         "toolbar:workspace")
    view.btn_connect_tool, view.btn_board_health = connect, health
    return tools


def mouse_press(view, event) -> bool:
    return BoardTools.for_view(view).connect.press(event)


def mouse_move(view, event) -> bool:
    return BoardTools.for_view(view).connect.move(event)


def mouse_release(view, event) -> bool:
    return BoardTools.for_view(view).connect.release(event)


def escape(view) -> bool:
    """Esc on the board: cancel a connect drag, else turn the tool off, else clear focus."""
    return BoardTools.for_view(view).connect.escape() or argument_focus.clear(view)


RESYNC_RETRY_MS = 250


def _busy(view) -> bool:
    """A dialog, menu or drag still holds canvas items: rebuilding the scene now would delete them."""
    from PySide6.QtWidgets import QApplication
    return bool(QApplication.activeModalWidget() or QApplication.activePopupWidget()
                or QApplication.mouseButtons() != Qt.MouseButton.NoButton
                or getattr(view, "connecting_node", None) is not None
                or _typing_in_card(view))


def _typing_in_card(view) -> bool:
    scene = getattr(view, "scene_obj", None)
    item = scene.focusItem() if scene is not None else None
    flags = item.textInteractionFlags() if item is not None and hasattr(item, "textInteractionFlags") else None
    return bool(flags is not None and flags & Qt.TextInteractionFlag.TextEditable)


def schedule_resync(view) -> None:
    """Rebuild the canvas from storage after an outside change, once nothing is using its items.
    Repeated requests while waiting collapse into one rebuild."""
    from PySide6.QtCore import QTimer
    if getattr(view, "_resync_pending", False):
        return
    view._resync_pending = True

    def run():
        if _busy(view):
            QTimer.singleShot(RESYNC_RETRY_MS, view, run)
            return
        view._resync_pending = False
        view._sync_workspace()

    QTimer.singleShot(0, view, run)
