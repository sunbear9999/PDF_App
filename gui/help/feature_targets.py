"""
gui/help/feature_targets.py

The controls that tutorials point at, by the dock they are in, and ``window_open.<name>``:
is that window on screen. Registered on the ``ui_target_registry`` by ``install_guidance``.

A control is looked up when a step asks for it, so docks may be opened, closed and made again.
Add a row here for a new control; do not add setup code to the dock.
"""
from __future__ import annotations

from typing import Any, Optional

from PySide6.QtWidgets import QApplication, QWidget

from core.help.walkthrough_conditions import TAG_FOLDERS
from core.help.walkthrough_counts import JUMPS, NOTES_OPENED, Count
from gui.components.note_popover import NotePopover

CONTROLS = {        # target id → (dock id, attributes that lead to the control[, what to press when it is hidden])
    "workspace.new_card": ("workspaces", "btn_add_main_idea"),
    "workspace.find_evidence": ("workspaces", "btn_find_evidence"),
    "workspace.more_tools": ("workspaces", "btn_toggle_row2"),
    "workspace.connect": ("workspaces", "btn_connect_tool", "btn_toggle_row2"),
    "workspace.health": ("workspaces", "btn_board_health", "btn_toggle_row2"),
    "notes.scope": ("notes", "scope_combo"),
    "essays.new": ("essays", "btn_new"),
    "essays.title": ("essays", "title_input"),
    "chat.input": ("research", "tab_chat.input_wrapper"),
    "brainstorm.guidance": ("research", "tab_plan.methodology_bar.grounding"),
    "brainstorm.library": ("research", "tab_plan.methodology_bar.more"),
    "brainstorm.input": ("research", "tab_plan.input_wrapper"),
    "scratchpad.editor": ("scratchpads", "editor"),
    "todo.quick": ("todo", "quick"),
    "todo.list": ("todo", "view_widget"),
    "intelligence.scope": ("intelligence", "scope"),
}
WINDOWS = {         # name → class of the window
    "settings": "GlobalSettingsDialog",
    "methodology_library": "MethodologyLibraryDialog",
    "find_evidence": "EvidenceCandidatesDialog",
    "board_health": "BoardHealthDialog",
}


def install_feature_targets(registry, main_window) -> None:
    manager = main_window.dock_manager
    toolbar = getattr(main_window, "top_toolbar", None)
    registry.register_resolver("toolbar.settings_btn", lambda: getattr(toolbar, "btn_settings", None))
    registry.register_resolver("explorer.add_btn", lambda: _explorer(main_window, "add_pdf_btn"))
    registry.register_resolver("explorer.tag_folders", lambda: _explorer(main_window, "tag_folder_toggle"))
    registry.register_condition(TAG_FOLDERS, lambda: _folders_on(_explorer(main_window, "tag_folder_toggle")))
    registry.register_resolver("reader.note_box", _note_box)
    registry.register_count(NOTES_OPENED, lambda: Count(NOTES_OPENED, NotePopover.opened))
    for target_id, (dock_id, *paths) in CONTROLS.items():
        registry.register_resolver(target_id, lambda d=dock_id, p=paths: _shown(_content(manager, d), p))
    registry.register_condition_family("window_open", window_open)
    registry.register_count(JUMPS, lambda: Count(JUMPS, getattr(getattr(main_window, "viewer", None), "jumps", 0)))


def window_open(name: str) -> bool:
    wanted = WINDOWS.get(name)
    return any(type(widget).__name__ == wanted and widget.isVisible() for widget in QApplication.topLevelWidgets())


def _content(manager: Any, dock_id: str) -> Optional[QWidget]:
    """The Research Assistant is itself the dock; the others hold their content."""
    found = manager.get_instances(dock_id) if dock_id == "research" else manager.get_inner_widgets(dock_id)
    return found[0] if found else None


def _shown(content: Any, paths: list[str]) -> Optional[QWidget]:
    """The control, or while it is hidden the button that shows it."""
    found = [_inside(content, path) for path in paths]
    return next((control for control in found if control is not None and control.isVisible()), found[0])


def _inside(widget: Any, path: str) -> Optional[QWidget]:
    for name in path.split("."):
        widget = getattr(widget, name, None)
    return widget


def _folders_on(button: Any) -> bool:
    return button is not None and button.isChecked()


def _note_box() -> Optional[QWidget]:
    """The small note box that is open on a highlight."""
    return next((box for box in QApplication.allWidgets() if isinstance(box, NotePopover) and box.isVisible()), None)


def _explorer(main_window: Any, control: str) -> Optional[QWidget]:
    from gui.components.document_explorer import DocumentExplorer
    explorer = main_window.findChild(DocumentExplorer)
    return getattr(explorer, control, None) if explorer is not None else None
