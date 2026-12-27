"""
gui/components/dialogs/settings_dialog.py

Global Settings dialog.  Currently contains one tab: Shortcuts.
Add future tabs (Appearance, AI Defaults, etc.) by appending to self.tabs.

Opens via main_window._open_settings() through the DialogManager (singleton,
modeless).  Reads from and writes to AppContext.keybinding_registry.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QCheckBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.registries import release_availability
from gui.base import BaseDialog
from gui.components.tab_strip import SectionTabs
from gui.icons import icon, with_icon

if TYPE_CHECKING:
    from gui.app_context import AppContext
    from gui.managers.keybinding_registry import KeybindingRegistry, KeySpec


def _qt_enum_int(value) -> int:
    """Return the integer payload for PySide/PyQt enum and flag values."""
    raw_value = getattr(value, "value", value)
    return int(raw_value)


def _key_sequence_from_event(event) -> str:
    """
    Convert a Qt key event into the registry's portable key string format.

    PySide6 returns enum/flag objects for modifiers on newer versions, so
    relying on int(event.modifiers()) raises TypeError. Prefer Qt's native
    keyCombination() when available, and fall back to unwrapping enum values.
    """
    if hasattr(event, "keyCombination"):
        key_combination = event.keyCombination()
        try:
            sequence = QKeySequence(key_combination)
        except TypeError:
            sequence = QKeySequence(key_combination.toCombined())
    else:
        key_combo = _qt_enum_int(event.modifiers()) | _qt_enum_int(event.key())
        sequence = QKeySequence(key_combo)
    return sequence.toString(QKeySequence.SequenceFormat.PortableText)


# ──────────────────────────────────────────────────────────────────────────────
# KeyCaptureWidget
# ──────────────────────────────────────────────────────────────────────────────

class KeyCaptureWidget(QLineEdit):
    """
    A read-only QLineEdit that captures the next key sequence pressed while
    it has focus and emits sequence_captured(str).

    Click to activate capture; press Escape to cancel.
    """
    sequence_captured = Signal(str)

    _MODIFIER_ONLY = {
        Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt,
        Qt.Key.Key_Meta, Qt.Key.Key_Super_L, Qt.Key.Key_Super_R,
        Qt.Key.Key_AltGr,
    }

    def __init__(self, current_key: str = "", theme: Optional[dict] = None, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme or {}
        self._current_key = current_key
        self._capturing = False
        self.setReadOnly(True)
        self.setPlaceholderText("None")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setText(current_key)
        self._apply_idle_style()

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def get_key(self) -> str:
        return self._current_key

    def set_key(self, key_str: str) -> None:
        self._current_key = key_str
        self.setText(key_str)
        self._apply_idle_style()

    def mark_conflict(self, has_conflict: bool) -> None:
        error = self._theme.get("error", "#ff4444")
        border = self._theme.get("border", "#555")
        bg = self._theme.get("bg_input", "#3a3a3a")
        if has_conflict:
            self.setStyleSheet(
                f"QLineEdit {{ background: {bg}; border: 2px solid {error}; "
                f"border-radius: 4px; color: {error}; padding: 3px 6px; }}"
            )
        else:
            self._apply_idle_style()

    # ------------------------------------------------------------------
    # Qt event overrides
    # ------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:
        self._start_capture()

    def keyPressEvent(self, event) -> None:
        if not self._capturing:
            super().keyPressEvent(event)
            return

        if event.key() == Qt.Key.Key_Escape:
            self._cancel_capture()
            event.accept()
            return

        if event.key() in self._MODIFIER_ONLY:
            event.accept()
            return

        key_str = _key_sequence_from_event(event)

        if key_str:
            self._current_key = key_str
            self.setText(key_str)
            self._end_capture()
            self.sequence_captured.emit(key_str)
        event.accept()

    def focusOutEvent(self, event) -> None:
        if self._capturing:
            self._cancel_capture()
        super().focusOutEvent(event)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _start_capture(self) -> None:
        self._capturing = True
        accent = self._theme.get("accent", "#b366ff")
        bg = self._theme.get("bg_input", "#3a3a3a")
        self.setStyleSheet(
            f"QLineEdit {{ background: {bg}; border: 2px solid {accent}; "
            f"border-radius: 4px; color: {accent}; padding: 3px 6px; }}"
        )
        self.setPlaceholderText("Press keys…")
        self.setText("")
        self.setFocus()

    def _end_capture(self) -> None:
        self._capturing = False
        self.setPlaceholderText("None")
        self._apply_idle_style()

    def _cancel_capture(self) -> None:
        self._capturing = False
        self.setText(self._current_key)
        self.setPlaceholderText("None")
        self._apply_idle_style()

    def _apply_idle_style(self) -> None:
        bg = self._theme.get("bg_input", "#3a3a3a")
        fg = self._theme.get("text_main", "#fff")
        border = self._theme.get("border", "#555")
        self.setStyleSheet(
            f"QLineEdit {{ background: {bg}; border: 1px solid {border}; "
            f"border-radius: 4px; color: {fg}; padding: 3px 6px; }}"
        )


# ──────────────────────────────────────────────────────────────────────────────
# ShortcutsTab
# ──────────────────────────────────────────────────────────────────────────────

class ShortcutsTab(QWidget):
    """
    Full shortcuts editor: scope list on the left, shortcut table on the right.

    Pending changes are collected in-memory and applied only when the parent
    dialog's Apply / OK button calls apply_changes().
    """

    def __init__(
        self,
        keybinding_registry: "KeybindingRegistry",
        theme: dict,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._kr = keybinding_registry
        self._theme = theme
        self._pending: Dict[str, str] = {}  # action_id → new key (not yet saved)
        self._current_scope: Optional[str] = None
        self._capture_widgets: Dict[str, KeyCaptureWidget] = {}  # action_id → widget

        self._build_ui()
        self._populate_scopes()

    # ------------------------------------------------------------------
    # Public API (called by parent dialog)
    # ------------------------------------------------------------------

    def apply_changes(self) -> None:
        """Persist all pending keybinding changes."""
        for action_id, key_str in list(self._pending.items()):
            if key_str:
                self._kr.set_override(action_id, key_str)
            else:
                self._kr.clear_override(action_id)
        self._pending.clear()
        with_icon(self._status_lbl, "", "")

    def has_pending(self) -> bool:
        return bool(self._pending)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        t = self._theme
        bg = t.get("bg_main", "#1e1e1e")
        bg_panel = t.get("bg_panel", "#2b2b2b")
        bg_input = t.get("bg_input", "#3a3a3a")
        fg = t.get("text_main", "#fff")
        fg_muted = t.get("text_muted", "#999")
        border = t.get("border", "#555")
        accent = t.get("accent", "#b366ff")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ── search bar ──────────────────────────────────────────────
        search_bar = QFrame()
        search_bar.setStyleSheet(
            f"QFrame {{ background: {bg_panel}; border-bottom: 1px solid {border}; }}"
        )
        sb_layout = QHBoxLayout(search_bar)
        sb_layout.setContentsMargins(10, 6, 10, 6)

        self._search_edit = QLineEdit()
        self._search_edit.setPlaceholderText("Filter shortcuts…")
        self._search_edit.setStyleSheet(
            f"QLineEdit {{ background: {bg_input}; border: 1px solid {border}; "
            f"border-radius: 4px; color: {fg}; padding: 4px 8px; }}"
        )
        self._search_edit.textChanged.connect(self._on_search_changed)
        sb_layout.addWidget(self._search_edit)

        btn_reset_all = with_icon(QPushButton("Reset All to Defaults"), "reset")
        btn_reset_all.setStyleSheet(
            f"QPushButton {{ background: transparent; border: 1px solid {border}; "
            f"border-radius: 4px; color: {fg_muted}; padding: 4px 10px; }}"
            f"QPushButton:hover {{ background: {bg_input}; color: {fg}; }}"
        )
        btn_reset_all.clicked.connect(self._on_reset_all)
        sb_layout.addWidget(btn_reset_all)
        outer.addWidget(search_bar)

        # ── scope list + table splitter ──────────────────────────────
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setStyleSheet(
            f"QSplitter::handle {{ background: {border}; width: 1px; }}"
        )

        # Left: scope list
        self._scope_list = QListWidget()
        self._scope_list.setFixedWidth(180)
        self._scope_list.setStyleSheet(
            f"QListWidget {{ background: {bg_panel}; border: none; color: {fg}; "
            f"font-size: 13px; outline: none; }}"
            f"QListWidget::item {{ padding: 8px 12px; border-radius: 4px; }}"
            f"QListWidget::item:selected {{ background: {accent}; color: white; }}"
            f"QListWidget::item:hover:!selected {{ background: {bg_input}; }}"
        )
        self._scope_list.currentRowChanged.connect(self._on_scope_selected)
        splitter.addWidget(self._scope_list)

        # Right: table + status
        right_widget = QWidget()
        right_widget.setStyleSheet(f"background: {bg};")
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        # Scope title
        self._scope_title = QLabel()
        self._scope_title.setStyleSheet(
            f"color: {fg_muted}; font-size: 11px; padding: 8px 12px 4px 12px; "
            f"background: {bg}; font-weight: bold; letter-spacing: 1px; "
            f"text-transform: uppercase;"
        )
        right_layout.addWidget(self._scope_title)

        # Shortcut table
        self._table = QTableWidget()
        self._table.setColumnCount(4)
        self._table.setHorizontalHeaderLabels(["Action", "Description", "Shortcut", "Default"])
        self._table.setShowGrid(False)
        self._table.setAlternatingRowColors(False)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._table.verticalHeader().hide()
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(2, 160)
        self._table.setColumnWidth(3, 120)
        self._table.setStyleSheet(
            f"QTableWidget {{ background: {bg}; color: {fg}; border: none; "
            f"gridline-color: transparent; outline: none; }}"
            f"QTableWidget::item {{ padding: 4px 8px; border-bottom: 1px solid {border}; }}"
            f"QHeaderView::section {{ background: {bg_panel}; color: {fg_muted}; "
            f"border: none; border-bottom: 1px solid {border}; padding: 6px 8px; "
            f"font-size: 11px; font-weight: bold; letter-spacing: 1px; }}"
        )
        self._table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        right_layout.addWidget(self._table)

        # Status bar
        self._status_lbl = QLabel("")
        self._status_lbl.setStyleSheet(
            f"color: {t.get('warning', '#ffaa00')}; font-size: 11px; "
            f"padding: 4px 12px; background: {bg_panel}; "
            f"border-top: 1px solid {border};"
        )
        self._status_lbl.hide()
        right_layout.addWidget(self._status_lbl)

        splitter.addWidget(right_widget)
        splitter.setSizes([180, 600])
        outer.addWidget(splitter)

    def _populate_scopes(self) -> None:
        self._scope_list.blockSignals(True)
        self._scope_list.clear()
        scopes = self._kr.get_scopes()
        for scope, label in scopes:
            from gui.managers.keybinding_registry import SCOPE_ICONS
            icon = SCOPE_ICONS.get(scope, "tools")
            item = with_icon(QListWidgetItem(label), icon)
            item.setData(Qt.ItemDataRole.UserRole, scope)
            self._scope_list.addItem(item)
        self._scope_list.blockSignals(False)
        if self._scope_list.count() > 0:
            self._scope_list.setCurrentRow(0)

    def _populate_table(self, scope: str) -> None:
        from gui.managers.keybinding_registry import SCOPE_LABELS, SCOPE_ICONS
        self._capture_widgets.clear()
        specs = self._kr.get_specs_for_scope(scope)
        icon = SCOPE_ICONS.get(scope, "tools")
        label = SCOPE_LABELS.get(scope, scope.replace("_", " ").title())
        with_icon(self._scope_title, icon, label.upper())

        search = self._search_edit.text().strip().lower()

        self._table.setRowCount(0)
        t = self._theme
        fg = t.get("text_main", "#fff")
        fg_muted = t.get("text_muted", "#999")
        border = t.get("border", "#555")
        accent = t.get("accent", "#b366ff")

        for spec in specs:
            if search and search not in spec.label.lower() and search not in spec.description.lower():
                continue

            row = self._table.rowCount()
            self._table.insertRow(row)
            self._table.setRowHeight(row, 38)

            # Col 0: Action label
            lbl_item = QTableWidgetItem(spec.label)
            lbl_item.setForeground(QColor(fg))
            lbl_item.setData(Qt.ItemDataRole.UserRole, spec.action_id)
            lbl_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self._table.setItem(row, 0, lbl_item)

            # Col 1: Description
            desc_item = QTableWidgetItem(spec.description)
            desc_item.setForeground(QColor(fg_muted))
            desc_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self._table.setItem(row, 1, desc_item)

            # Col 2: Key capture widget
            pending_key = self._pending.get(spec.action_id)
            current_key = pending_key if pending_key is not None else self._kr.get_effective_key(spec.action_id)
            capture = KeyCaptureWidget(current_key, theme=self._theme)
            capture.sequence_captured.connect(
                lambda key, aid=spec.action_id, cap=capture: self._on_key_captured(aid, key, cap)
            )
            if pending_key is not None and pending_key != spec.default_key:
                # Show pending override indicator
                pass
            self._capture_widgets[spec.action_id] = capture
            self._table.setCellWidget(row, 2, capture)

            # Col 3: Default + reset button
            default_widget = QWidget()
            default_layout = QHBoxLayout(default_widget)
            default_layout.setContentsMargins(4, 2, 4, 2)
            default_layout.setSpacing(4)

            default_lbl = QLabel(spec.default_key or "—")
            default_lbl.setStyleSheet(f"color: {fg_muted}; font-size: 11px;")
            default_layout.addWidget(default_lbl)

            has_override = self._kr.has_override(spec.action_id) or spec.action_id in self._pending
            if has_override:
                btn_reset = with_icon(QPushButton(""), "reset")
                btn_reset.setToolTip(f"Reset to default: {spec.default_key or 'None'}")
                btn_reset.setFixedSize(22, 22)
                btn_reset.setStyleSheet(
                    f"QPushButton {{ background: transparent; border: 1px solid {border}; "
                    f"border-radius: 4px; color: {fg_muted}; font-size: 11px; }}"
                    f"QPushButton:hover {{ color: {accent}; border-color: {accent}; }}"
                )
                btn_reset.clicked.connect(
                    lambda checked=False, aid=spec.action_id: self._on_reset_action(aid)
                )
                default_layout.addWidget(btn_reset)

            default_layout.addStretch()
            self._table.setCellWidget(row, 3, default_widget)

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_scope_selected(self, row: int) -> None:
        item = self._scope_list.item(row)
        if not item:
            return
        scope = item.data(Qt.ItemDataRole.UserRole)
        self._current_scope = scope
        self._populate_table(scope)

    def _on_search_changed(self, text: str) -> None:
        if self._current_scope:
            self._populate_table(self._current_scope)

    def _on_key_captured(self, action_id: str, key_str: str, capture: KeyCaptureWidget) -> None:
        spec = self._kr._specs.get(action_id)
        scope = spec.scope if spec else ""

        # Check for conflicts in same scope first, then globally
        conflicts = self._kr.find_conflicts(key_str, exclude_id=action_id, scope=scope)
        if not conflicts:
            conflicts = self._kr.find_conflicts(key_str, exclude_id=action_id)

        # Also check pending changes
        for aid, k in self._pending.items():
            if aid != action_id and k == key_str:
                c_spec = self._kr._specs.get(aid)
                if c_spec and c_spec not in conflicts:
                    conflicts.append(c_spec)

        if conflicts:
            names = ", ".join(f"'{c.label}'" for c in conflicts[:2])
            with_icon(self._status_lbl, "warning", f"'{key_str}' is already used by: {names}. "
                "Click Apply/OK to override, or press Escape to cancel."
            )
            self._status_lbl.show()
            capture.mark_conflict(True)
        else:
            with_icon(self._status_lbl, "", "")
            self._status_lbl.hide()
            capture.mark_conflict(False)

        self._pending[action_id] = key_str

    def _on_reset_action(self, action_id: str) -> None:
        self._kr.clear_override(action_id)
        self._pending.pop(action_id, None)
        if self._current_scope:
            self._populate_table(self._current_scope)
        with_icon(self._status_lbl, "", "")
        self._status_lbl.hide()

    def _on_reset_all(self) -> None:
        reply = QMessageBox.question(
            self,
            "Reset All Shortcuts",
            "Reset every shortcut to its default? This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._kr.reset_all()
        self._pending.clear()
        with_icon(self._status_lbl, "", "")
        self._status_lbl.hide()
        if self._current_scope:
            self._populate_table(self._current_scope)


class LLMControlsTab(QWidget):
    """Per-blueprint LLM option editor backed by LLMSettingsService."""

    def __init__(self, app_context: "AppContext", theme: dict, parent=None) -> None:
        super().__init__(parent)
        self._ctx = app_context
        self._service = getattr(app_context, "llm_settings_service", None)
        self._theme = theme
        self._current_blueprint_id: Optional[str] = None
        self._row_widgets: Dict[str, dict] = {}
        self._current_steps: list = []
        self._input_style = (
            f"background: {theme.get('bg_input', '#3a3a3a')}; "
            f"color: {theme.get('text_main', '#fff')}; "
            f"border: 1px solid {theme.get('border', '#555')}; "
            "border-radius: 4px; padding: 3px;"
        )
        self._button_style = (
            f"background: {theme.get('bg_input', '#3a3a3a')}; color: {theme.get('text_main', '#fff')}; "
            f"border: 1px solid {theme.get('border', '#555')}; "
            "border-radius: 4px; padding: 4px 8px;"
        )
        self._build_ui()
        self._populate_blueprints()

    def _build_ui(self) -> None:
        t = self._theme
        bg = t.get("bg_main", "#1e1e1e")
        bg_panel = t.get("bg_panel", "#2b2b2b")
        bg_input = t.get("bg_input", "#3a3a3a")
        fg = t.get("text_main", "#fff")
        muted = t.get("text_muted", "#999")
        border = t.get("border", "#555")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setStyleSheet(f"QSplitter::handle {{ background: {border}; width: 1px; }}")

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(8, 8, 8, 8)
        left_title = QLabel("Registered Blueprints")
        left_title.setStyleSheet(f"color: {fg}; font-weight: 700; padding: 0 2px 4px 2px;")
        left_layout.addWidget(left_title)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Filter by blueprint name or id...")
        self._search.textChanged.connect(self._populate_blueprints)
        self._search.setStyleSheet(f"background: {bg_input}; color: {fg}; border: 1px solid {border}; border-radius: 4px; padding: 5px;")
        left_layout.addWidget(self._search)
        self._blueprint_list = QListWidget()
        self._blueprint_list.currentRowChanged.connect(self._on_blueprint_selected)
        self._blueprint_list.setUniformItemSizes(False)
        self._blueprint_list.setStyleSheet(
            f"QListWidget {{ background: {bg_panel}; color: {fg}; border: 1px solid {border}; border-radius: 4px; }}"
            f"QListWidget::item {{ padding: 8px 7px; border-bottom: 1px solid {border}; }}"
            f"QListWidget::item:selected {{ background: {bg_input}; color: {fg}; }}"
        )
        left_layout.addWidget(self._blueprint_list)
        self.btn_prompts = QPushButton("Open the Prompt Editor")
        self.btn_prompts.setToolTip("Change the instructions Papyrus sends to a model. Each can be restored.")
        self.btn_prompts.setStyleSheet(self._button_style)
        self.btn_prompts.clicked.connect(self._open_prompt_editor)
        left_layout.addWidget(self.btn_prompts)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self._title = QLabel("Select a blueprint")
        self._title.setStyleSheet(f"color: {fg}; font-weight: 700; padding: 10px 12px 2px 12px; background: {bg};")
        right_layout.addWidget(self._title)
        self._step_hint = QLabel("Choose a blueprint to edit per-step LLM defaults.")
        self._step_hint.setWordWrap(True)
        self._step_hint.setStyleSheet(f"color: {muted}; padding: 0 12px 8px 12px; background: {bg};")
        right_layout.addWidget(self._step_hint)
        self._table = QTableWidget()
        self._table.setColumnCount(7)
        self._table.setHorizontalHeaderLabels(["Step", "Temp", "Predict", "Ctx", "JSON", "Stops", "Reset"])
        self._table.verticalHeader().hide()
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(False)
        self._table.setStyleSheet(
            f"QTableWidget {{ background: {bg}; color: {fg}; border: none; gridline-color: {border}; }}"
            f"QTableWidget::item {{ color: {fg}; padding: 4px; }}"
            f"QHeaderView::section {{ background: {bg_panel}; color: {muted}; border: none; padding: 6px; }}"
        )
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 7):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(1, 92)
        self._table.setColumnWidth(2, 116)
        self._table.setColumnWidth(3, 116)
        self._table.setColumnWidth(4, 64)
        self._table.setColumnWidth(5, 150)
        self._table.setColumnWidth(6, 78)
        right_layout.addWidget(self._table)
        splitter.addWidget(right)
        splitter.setSizes([300, 820])
        outer.addWidget(splitter)

    def _populate_blueprints(self) -> None:
        self._blueprint_list.blockSignals(True)
        current = self._current_blueprint_id
        self._blueprint_list.clear()
        if not self._service:
            unavailable = QListWidgetItem("LLM settings service unavailable")
            unavailable.setFlags(Qt.ItemFlag.NoItemFlags)
            self._blueprint_list.addItem(unavailable)
            self._blueprint_list.blockSignals(False)
            return
        needle = self._search.text().strip().lower() if hasattr(self, "_search") else ""
        selected_row = -1
        for item in self._service.list_blueprints(include_empty=True):
            label_text = str(item.get("label") or item.get("id") or "")
            bp_id = str(item.get("id") or "")
            if needle and needle not in label_text.lower() and needle not in bp_id.lower():
                continue
            if not release_availability.is_available(release_availability.BLUEPRINT_FEATURES.get(bp_id, "")):
                continue
            row = self._blueprint_list.count()
            count = int(item.get("step_count") or 0)
            step_label = f"{count} LLM step" if count == 1 else f"{count} LLM steps"
            label = f"{label_text}\n{bp_id} • {step_label}"
            widget_item = QListWidgetItem(label)
            widget_item.setToolTip(f"{label_text}\nBlueprint id: {bp_id}\n{step_label}")
            widget_item.setData(Qt.ItemDataRole.UserRole, item)
            self._blueprint_list.addItem(widget_item)
            if bp_id == current:
                selected_row = row
        self._blueprint_list.blockSignals(False)
        if self._blueprint_list.count():
            if selected_row < 0:
                selected_row = 0
            self._blueprint_list.setCurrentRow(selected_row)
        else:
            self._current_blueprint_id = None
            self._title.setText("No matching blueprints")
            self._step_hint.setText("Clear the filter to browse registered blueprints.")
            self._populate_steps([])

    def _open_prompt_editor(self) -> None:
        from gui.components.dialogs.prompt_editor_dialog import PromptEditorDialog
        ctx, parent = self._ctx, self.window().parentWidget() or self.window()
        ctx.dialog_manager.show(PromptEditorDialog, key="prompt_editor", singleton=True, factory=lambda:
                                PromptEditorDialog(ctx.prompt_manager, parent, app_context=ctx))

    def _on_blueprint_selected(self, row: int) -> None:
        item = self._blueprint_list.item(row)
        if not item or not self._service:
            return
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, dict):
            return
        self._current_blueprint_id = data.get("id")
        steps = self._service.list_blueprint_steps(self._current_blueprint_id)
        count = len(steps)
        self._title.setText(data.get("label") or self._current_blueprint_id or "Blueprint")
        if count:
            suffix = "step" if count == 1 else "steps"
            self._step_hint.setText(f"{count} configurable LLM_QUERY {suffix}. Overrides are saved per project and applied at runtime.")
        else:
            self._step_hint.setText("This registered blueprint does not contain any configurable LLM_QUERY steps.")
        self._populate_steps(steps)

    def _populate_steps(self, steps: list) -> None:
        self._row_widgets.clear()
        self._current_steps = list(steps or [])
        self._table.setRowCount(0)
        self._table.setVisible(bool(steps))
        for step in steps:
            row = self._table.rowCount()
            self._table.insertRow(row)
            self._table.setRowHeight(row, 42)
            default = step.get("defaults", {})
            effective = step.get("effective", {})
            step_path = step["step_path"]

            overridden = bool(step.get("overrides"))
            step_name = str(step.get("step_id") or step_path)
            label_text = f"{step_name}{' *' if overridden else ''}"
            if step_path != step_name:
                label_text = f"{label_text}\n{step_path}"
            label = QTableWidgetItem(label_text)
            label.setToolTip(f"Defaults: {json.dumps(default, sort_keys=True)}")
            label.setForeground(QColor(self._theme.get("text_main", "#fff")))
            self._table.setItem(row, 0, label)

            temp = QDoubleSpinBox()
            temp.setRange(0.0, 2.0)
            temp.setSingleStep(0.05)
            temp.setDecimals(2)
            temp.setValue(self._float(effective.get("temperature"), 0.7))
            temp.setMinimumWidth(86)
            temp.setStyleSheet(self._input_style)
            self._table.setCellWidget(row, 1, temp)

            predict = QSpinBox()
            predict.setRange(1, 200000)
            predict.setValue(self._int(effective.get("num_predict"), 2048))
            predict.setMinimumWidth(110)
            predict.setStyleSheet(self._input_style)
            self._table.setCellWidget(row, 2, predict)

            ctx = QSpinBox()
            ctx.setRange(512, 262144)
            ctx.setSingleStep(1024)
            ctx.setValue(self._int(effective.get("num_ctx"), 16384))
            ctx.setMinimumWidth(110)
            ctx.setStyleSheet(self._input_style)
            self._table.setCellWidget(row, 3, ctx)

            json_mode = QCheckBox()
            json_mode.setChecked(self._bool(effective.get("json_mode", False)))
            json_mode.setStyleSheet(f"color: {self._theme.get('text_main', '#fff')};")
            self._table.setCellWidget(row, 4, json_mode)

            stops = QLineEdit()
            raw_stops = effective.get("stop_sequences", "")
            stops.setText("\n".join(raw_stops) if isinstance(raw_stops, list) else str(raw_stops or ""))
            stops.setPlaceholderText("one stop per line")
            stops.setMinimumWidth(140)
            stops.setStyleSheet(self._input_style)
            self._table.setCellWidget(row, 5, stops)

            reset = QPushButton("Reset")
            reset.clicked.connect(lambda checked=False, path=step_path: self._reset_step(path))
            reset.setMinimumWidth(68)
            reset.setStyleSheet(self._button_style)
            self._table.setCellWidget(row, 6, reset)

            self._row_widgets[step_path] = {
                "temperature": temp,
                "num_predict": predict,
                "num_ctx": ctx,
                "json_mode": json_mode,
                "stop_sequences": stops,
                "_defaults": default,
            }

    def apply_changes(self) -> None:
        if not self._service or not self._current_blueprint_id:
            return
        for step_path, widgets in self._row_widgets.items():
            stops_text = widgets["stop_sequences"].text().strip()
            values = {
                "temperature": widgets["temperature"].value(),
                "num_predict": widgets["num_predict"].value(),
                "num_ctx": widgets["num_ctx"].value(),
                "json_mode": widgets["json_mode"].isChecked(),
            }
            if stops_text:
                values["stop_sequences"] = [line.strip() for line in stops_text.splitlines() if line.strip()]
            overrides = {}
            defaults = widgets.get("_defaults", {})
            for key, value in values.items():
                default_value = defaults.get(key)
                if key in {"num_predict", "num_ctx"}:
                    same = self._int(default_value, None) == int(value)
                elif key == "temperature":
                    same = abs(self._float(default_value, -999.0) - float(value)) < 0.0001
                elif key == "json_mode":
                    same = self._bool(default_value) == bool(value)
                else:
                    same = default_value == value
                if not same:
                    overrides[key] = value
            self._service.set_step_overrides(self._current_blueprint_id, step_path, overrides)
        self._on_blueprint_selected(self._blueprint_list.currentRow())

    def _reset_step(self, step_path: str) -> None:
        if self._service and self._current_blueprint_id:
            self._service.reset_step_overrides(self._current_blueprint_id, step_path)
            self._on_blueprint_selected(self._blueprint_list.currentRow())

    @staticmethod
    def _int(value, default) -> int:
        try:
            return int(value)
        except Exception:
            return default

    @staticmethod
    def _float(value, default: float) -> float:
        try:
            return float(value)
        except Exception:
            return default

    @staticmethod
    def _bool(value) -> bool:
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}


class ComingSoonSettingsTab(QWidget):
    """Inert placeholder for work-in-progress settings areas."""

    def __init__(self, title: str, message: str, theme: dict, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme or {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 28, 28, 28)
        layout.setSpacing(10)
        layout.addStretch()

        title_lbl = QLabel(title)
        title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_lbl.setStyleSheet(
            f"color: {self._theme.get('text_muted', '#999')}; "
            "font-size: 20px; font-weight: 700;"
        )
        layout.addWidget(title_lbl)

        body = QLabel(message)
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.setWordWrap(True)
        body.setStyleSheet(
            f"color: {self._theme.get('text_muted', '#999')}; "
            "font-size: 13px; padding: 0 48px;"
        )
        layout.addWidget(body)
        layout.addStretch()

    def apply_changes(self) -> None:
        return


# ──────────────────────────────────────────────────────────────────────────────
# GlobalSettingsDialog
# ──────────────────────────────────────────────────────────────────────────────

class GlobalSettingsDialog(BaseDialog):
    """
    Application-wide settings dialog, opened via the main toolbar Settings button.

    Structure
    ---------
    QTabWidget
      └─ "⌨️ Shortcuts"  →  ShortcutsTab

    To add a future tab: self.tabs.addTab(MyNewTab(...), "Tab Label")
    """

    def __init__(
        self,
        app_context: "AppContext",
        parent=None,
    ) -> None:
        kr = getattr(app_context, "keybinding_registry", None)
        theme = {}
        tm = getattr(app_context, "theme_manager", None)
        if tm:
            theme = tm.get_theme()

        super().__init__(
            title="Settings",
            theme=theme,
            parent=parent,
            modal=False,
            delete_on_close=True,
        )
        self._app_context = app_context
        self._kr = kr
        self._theme = theme

        self.setMinimumSize(820, 560)
        self.resize(960, 640)

        self._build_ui()
        self._apply_theme()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        t = self._theme
        bg = t.get("bg_main", "#1e1e1e")
        bg_panel = t.get("bg_panel", "#2b2b2b")
        fg = t.get("text_main", "#fff")
        border = t.get("border", "#555")
        accent = t.get("accent", "#b366ff")
        fg_muted = t.get("text_muted", "#999")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Tab widget
        self.tabs = SectionTabs(name="settings sections")
        self.tabs.setStyleSheet(f"QTabWidget::pane {{ border: none; background: {bg}; }}")
        self.tabs.strip.setStyleSheet(
            f"QTabBar::tab {{ background: {bg_panel}; color: {fg_muted}; "
            f"padding: 8px 20px; border: none; border-right: 1px solid {border}; "
            f"font-size: 13px; }}"
            f"QTabBar::tab:selected {{ background: {bg}; color: {fg}; "
            f"border-bottom: 2px solid {accent}; }}"
            f"QTabBar::tab:hover:!selected {{ background: {bg}; color: {fg}; }}"
        )

        if self._kr:
            self._shortcuts_tab = ShortcutsTab(self._kr, t)
        else:
            self._shortcuts_tab = _NoRegistryPlaceholder()

        from gui.components.dialogs.ai_setup_tab import AISetupSettingsTab
        self._ai_setup_tab = AISetupSettingsTab(self._app_context, t, parent=self)
        self.tabs.addTab(self._ai_setup_tab, icon("ai", self.tabs), "AI Setup")

        from gui.components.dialogs.general_settings_tab import GeneralSettingsTab
        self.tabs.addTab(GeneralSettingsTab(self._app_context, self), icon("settings", self.tabs), "General")
        from gui.components.dialogs.reading_settings_tab import ReadingSettingsTab
        self.tabs.addTab(ReadingSettingsTab(self._app_context, self), "Reading")
        from gui.components.dialogs.workspace_settings_tab import WorkspaceSettingsTab
        self.tabs.addTab(WorkspaceSettingsTab(self._app_context, self), icon("folder_open", self.tabs), "Workspace")

        from gui.components.dialogs.memory_tab import MemoryTab
        self._memory_tab = MemoryTab(self._app_context, t, parent=self)
        self.tabs.addTab(self._memory_tab, icon("brain", self.tabs), "Memory")

        from gui.components.dialogs.notifications_settings_tab import NotificationsSettingsTab
        self._notifications_tab = NotificationsSettingsTab(self._app_context, parent=self)
        self.tabs.addTab(self._notifications_tab, icon("bell", self.tabs), "Notifications")

        if release_availability.is_available(release_availability.WEB_COMPANION):
            self._web_app_tab = ComingSoonSettingsTab(
                "Web App", "Coming soon. The web companion is disabled while this feature is still in progress.",
                t, parent=self)
            web = self.tabs.addTab(self._web_app_tab, icon("phone", self.tabs), "Web App")
            self.tabs.setTabToolTip(web, "Coming soon")

        self._llm_controls_tab = LLMControlsTab(self._app_context, t, parent=self)
        self.tabs.addTab(self._llm_controls_tab, icon("brain", self.tabs), "LLM Controls")

        self.tabs.addTab(self._shortcuts_tab, icon("keyboard", self.tabs), "Shortcuts")

        from gui.components.dialogs.import_export_tab import ImportExportTab
        self._import_export_tab = ImportExportTab(self._app_context, theme=t, parent=self)
        self.tabs.addTab(self._import_export_tab, icon("package", self.tabs), "Import / Export")

        outer.addWidget(self.tabs.header)
        outer.addWidget(self.tabs, 1)

        # Button bar
        btn_bar = QFrame()
        btn_bar.setStyleSheet(
            f"QFrame {{ background: {bg_panel}; border-top: 1px solid {border}; }}"
        )
        btn_layout = QHBoxLayout(btn_bar)
        btn_layout.setContentsMargins(12, 8, 12, 8)
        btn_layout.setSpacing(8)
        btn_layout.addStretch()

        self._btn_apply = QPushButton("Apply")
        self._btn_ok = QPushButton("OK")
        self._btn_cancel = QPushButton("Cancel")

        for btn, is_accent in [
            (self._btn_cancel, False),
            (self._btn_apply, False),
            (self._btn_ok, True),
        ]:
            if is_accent:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {accent}; color: white; border: none; "
                    f"border-radius: 4px; padding: 6px 18px; font-weight: bold; }}"
                    f"QPushButton:hover {{ background: {t.get('accent_hover', accent)}; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {fg}; "
                    f"border: 1px solid {border}; border-radius: 4px; padding: 6px 18px; }}"
                    f"QPushButton:hover {{ background: {t.get('bg_input', '#3a3a3a')}; }}"
                )
            btn.setFixedHeight(32)
            btn_layout.addWidget(btn)

        self._btn_apply.clicked.connect(self._on_apply)
        self._btn_ok.clicked.connect(self._on_ok)
        self._btn_cancel.clicked.connect(self.reject)
        outer.addWidget(btn_bar)

    def focus_ai_setup(self, target: str = "") -> None:
        if hasattr(self, "_ai_setup_tab"):
            self.tabs.setCurrentWidget(self._ai_setup_tab)
            if target and hasattr(self._ai_setup_tab, "focus_item"):
                self._ai_setup_tab.focus_item(target)

    def focus_memory(self) -> None:
        if hasattr(self, "_memory_tab"):
            self.tabs.setCurrentWidget(self._memory_tab)

    def focus_notifications(self) -> None:
        if hasattr(self, "_notifications_tab"):
            self.tabs.setCurrentWidget(self._notifications_tab)

    def _apply_theme(self) -> None:
        t = self._theme
        self.setStyleSheet(
            f"QDialog {{ background: {t.get('bg_main', '#1e1e1e')}; "
            f"color: {t.get('text_main', '#fff')}; }}"
        )

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _on_apply(self) -> None:
        tab = self.tabs.currentWidget()
        if hasattr(tab, "apply_changes"):
            tab.apply_changes()

    def _on_ok(self) -> None:
        self._on_apply()
        self.accept()


# ──────────────────────────────────────────────────────────────────────────────
# Placeholder when KeybindingRegistry is unavailable
# ──────────────────────────────────────────────────────────────────────────────

class _NoRegistryPlaceholder(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lbl = QLabel("Keybinding registry not available.")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("color: #888;")
        layout = QVBoxLayout(self)
        layout.addWidget(lbl)
