"""
gui/help/walkthrough_panel.py

Non-modal dockable panel for the Guided Research Walkthrough.

All wording comes from ``core/help/content/research_walkthrough.yaml`` via
``HelpService.walkthrough_spec`` — no user-facing walkthrough prose is
hardcoded here. Colours come strictly from Qt ``palette()`` roles so the
panel tracks light/dark/custom themes automatically.
"""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QMessageBox,
    QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from core.help.models import TutorialStep
from core.help.walkthrough_loader import (
    WalkthroughHook, WalkthroughSpec, WalkthroughStep, load_research_walkthrough,
)
from gui.components.action_tooltips import tooltip
from gui.components.flow_layout import FlowLayout
from gui.help.walkthrough_cards import CalloutCard, CollapsibleCard, HooksBar

log = logging.getLogger(__name__)


class ResearchWalkthroughPanel(QWidget):
    """Dockable Guided Research Walkthrough that reuses the existing spotlight overlay."""

    def __init__(self, app_context, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._ctx = app_context
        self._hs = getattr(app_context, "help_service", None)
        self._spec: WalkthroughSpec = (
            getattr(self._hs, "walkthrough_spec", None) or load_research_walkthrough()
        )
        self._progress = getattr(self._hs, "progress_store", None)
        self._engine = getattr(self._hs, "tutorial_engine", None)
        self._bus = getattr(app_context, "bus", None)

        state = (
            self._progress.load_walkthrough_state(self._spec.id)
            if self._progress is not None
            else {"step_index": 0, "checked_ids": [], "completed": False, "banner_dismissed": False}
        )
        self._step_index = min(max(0, state["step_index"]), max(0, len(self._spec.steps) - 1))
        self._checked_ids: set[str] = set(state["checked_ids"])
        self._completed = bool(state["completed"])
        self._spotlight_pending = False
        self._check_boxes: list[tuple[str, QCheckBox]] = []
        self._keys_bound = False

        self._build_ui()
        self._connect_signals()
        self._bind_shortcuts()
        self._render_step()
        self.destroyed.connect(self._cleanup)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)
        self._build_header(root)
        self._build_scroll_area(root)
        self._build_footer(root)

    def _build_header(self, root: QVBoxLayout) -> None:
        title_row = QHBoxLayout()
        self._title_lbl = QLabel(f"<b>{self._spec.title}</b>", self)
        self._title_lbl.setWordWrap(True)
        self._step_counter = QLabel("", self)
        self._step_counter.setObjectName("WalkthroughCounter")
        title_row.addWidget(self._title_lbl, 1)
        title_row.addWidget(self._step_counter)
        root.addLayout(title_row)
        if self._spec.subtitle:
            sub = QLabel(self._spec.subtitle, self)
            sub.setWordWrap(True)
            root.addWidget(sub)
        self._progress_bar = QProgressBar(self)
        self._progress_bar.setMaximumHeight(8)
        self._progress_bar.setTextVisible(False)
        root.addWidget(self._progress_bar)
        jump_row = QHBoxLayout()
        self._jump_combo = QComboBox(self)
        self._jump_combo.setToolTip(self._spec.label("jump_tooltip", "Jump to any step"))
        self._jump_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for step in self._spec.steps:
            self._jump_combo.addItem(step.short_title, step.id)
        self._jump_combo.currentIndexChanged.connect(self._on_jump_changed)
        self._ai_badge = QLabel(self._spec.label("ai_off_badge", "AI is off — manual mode"), self)
        self._ai_badge.setWordWrap(True)
        self._ai_badge.setVisible(not self._is_ai_enabled())
        jump_row.addWidget(self._jump_combo, 1)
        jump_row.addWidget(self._ai_badge)
        root.addLayout(jump_row)

    def _build_scroll_area(self, root: QVBoxLayout) -> None:
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget(self._scroll)
        self._body_layout = QVBoxLayout(content)
        self._body_layout.setContentsMargins(0, 2, 4, 2)
        self._body_layout.setSpacing(8)

        self._disclaimer_card = CollapsibleCard(
            self._spec.disclaimer_title, self._spec.disclaimer, expanded=True, parent=content
        )
        self._body_layout.addWidget(self._disclaimer_card)

        self._example_card = None
        if self._spec.example_topic:
            self._example_card = CollapsibleCard(
                self._spec.example_topic_label, self._spec.example_topic, expanded=False, parent=content
            )
            self._body_layout.addWidget(self._example_card)

        self._step_title = QLabel("", content)
        self._step_title.setWordWrap(True)
        self._body_layout.addWidget(self._step_title)

        self._step_body = QLabel("", content)
        self._step_body.setWordWrap(True)
        self._step_body.setTextFormat(Qt.TextFormat.MarkdownText)
        self._step_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._habit_box, self._ai_off_box = CalloutCard(content), CalloutCard(content)
        self._contradiction_box, self._loop_box = CalloutCard(content), CalloutCard(content)
        for widget in (self._habit_box, self._step_body, self._ai_off_box, self._contradiction_box, self._loop_box):
            self._body_layout.addWidget(widget)

        self._checklist_header = QLabel("", content)
        self._checklist_header.setWordWrap(True)
        self._body_layout.addWidget(self._checklist_header)

        self._checklist_container = QWidget(content)
        self._checklist_layout = QVBoxLayout(self._checklist_container)
        self._checklist_layout.setContentsMargins(0, 0, 0, 0)
        self._checklist_layout.setSpacing(4)
        self._body_layout.addWidget(self._checklist_container)

        self._hooks_bar = HooksBar(content)
        self._body_layout.addWidget(self._hooks_bar)

        self._tip_lbl = QLabel("", content)
        self._tip_lbl.setWordWrap(True)
        self._tip_lbl.setTextFormat(Qt.TextFormat.MarkdownText)
        self._body_layout.addWidget(self._tip_lbl)

        self._completed_box = CalloutCard(content)
        self._body_layout.addWidget(self._completed_box)
        self._body_layout.addStretch(1)
        self._scroll.setWidget(content)
        root.addWidget(self._scroll, 1)

    def _build_footer(self, root: QVBoxLayout) -> None:
        self._status_lbl = QLabel("", self)
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setVisible(False)
        root.addWidget(self._status_lbl)
        btn_row = FlowLayout()
        self._show_where_btn = QPushButton(self._spec.label("show_where", "Show me where"), self)
        self._show_where_btn.setToolTip(tooltip(self._ctx, "app.walkthrough_show_where", "Highlight control"))
        self._show_where_btn.clicked.connect(self.show_where)
        self._prev_btn = QPushButton(self._spec.label("prev", "← Back"), self)
        self._prev_btn.setToolTip(tooltip(self._ctx, "app.walkthrough_prev", "Previous step"))
        self._prev_btn.clicked.connect(self.go_prev)
        self._next_btn = QPushButton(self._spec.label("next", "Next →"), self)
        self._next_btn.setToolTip(tooltip(self._ctx, "app.walkthrough_next", "Next step"))
        self._next_btn.clicked.connect(self.go_next)
        self._reset_btn = QPushButton(self._spec.label("reset", "Reset"), self)
        self._reset_btn.clicked.connect(self._confirm_reset)
        for btn in (self._show_where_btn, self._prev_btn, self._next_btn, self._reset_btn):
            btn_row.addWidget(btn)
        root.addLayout(btn_row)

    # ------------------------------------------------------------------
    # Rendering & state
    # ------------------------------------------------------------------

    @property
    def current_step(self) -> WalkthroughStep:
        return self._spec.steps[self._step_index]

    @property
    def current_step_index(self) -> int:
        return self._step_index

    def _render_step(self) -> None:
        step = self.current_step
        total = len(self._spec.steps)
        self._step_counter.setText(
            self._spec.label("progress_fmt", "Step {current} of {total}").format(
                current=self._step_index + 1, total=total
            )
        )
        self._jump_combo.blockSignals(True)
        self._jump_combo.setCurrentIndex(self._step_index)
        self._jump_combo.blockSignals(False)

        self._disclaimer_card.setVisible(self._step_index == 0)
        if self._example_card is not None:
            self._example_card.setVisible(self._step_index == 0)

        self._step_title.setText(f"<h3 style='margin:0;'>{step.title}</h3>")
        self._habit_box.set_content(self._spec.label("habit_heading", "Research habit"), step.habit)
        self._step_body.setText(step.body)

        ai_on = self._is_ai_enabled()
        self._ai_badge.setVisible(not ai_on)
        self._ai_off_box.set_content(
            self._spec.label("ai_off_badge", "AI is off — manual workflow shown"),
            step.ai_off_note if not ai_on else "",
            role=QPalette.ColorRole.Mid,
        )
        self._contradiction_box.set_content(
            self._spec.label("contradiction_heading", "Look for contradictions"),
            step.contradiction_tip,
        )
        self._loop_box.set_content(
            self._spec.label("loop_heading", "Continuing research loop"),
            step.loop_note,
            role=QPalette.ColorRole.Mid,
        )
        self._rebuild_checklist(step)
        self._rebuild_hooks(step, ai_on)
        self._tip_lbl.setVisible(bool(step.tip))
        if step.tip:
            self._tip_lbl.setText(f"**{self._spec.label('tip_heading', 'Tip')}:** {step.tip}")

        is_last = self._step_index >= total - 1
        self._prev_btn.setEnabled(self._step_index > 0)
        self._next_btn.setText(
            self._spec.label("finish", "Mark Complete") if is_last else self._spec.label("next", "Next →")
        )
        has_target = bool(step.target_id or step.hooks)
        self._show_where_btn.setVisible(has_target and not step.hooks)
        if step.target_id and not step.hooks:
            self._show_where_btn.setText(
                step.show_where_label or self._spec.label("show_where", "Show me where")
            )
        self._completed_box.set_content(
            self._spec.label("completed_title", "Walkthrough finished"),
            self._spec.label("completed_body", "") if (self._completed and is_last) else "",
        )
        self._update_progress_bar()
        self._scroll.verticalScrollBar().setValue(0)

    def _rebuild_checklist(self, step: WalkthroughStep) -> None:
        self._check_boxes.clear()
        while self._checklist_layout.count():
            item = self._checklist_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        has_items = bool(step.checklist)
        self._checklist_header.setVisible(has_items)
        self._checklist_container.setVisible(has_items)
        if not has_items:
            return

        for check in step.checklist:
            key = f"{step.id}.{check.id}"
            cb = QCheckBox(check.label, self._checklist_container)
            cb.setChecked(key in self._checked_ids)
            cb.toggled.connect(lambda checked, k=key: self._on_check_toggled(k, checked))
            self._checklist_layout.addWidget(cb)
            self._check_boxes.append((key, cb))
        self._refresh_checklist_header(step)

    def _refresh_checklist_header(self, step: WalkthroughStep) -> None:
        done = sum(1 for c in step.checklist if f"{step.id}.{c.id}" in self._checked_ids)
        fmt = self._spec.label("checklist_progress_fmt", "{done}/{total} checked")
        self._checklist_header.setText(
            f"<b>{self._spec.label('checklist_heading', 'Try this')}</b> "
            f"({fmt.format(done=done, total=len(step.checklist))})"
        )

    def _rebuild_hooks(self, step: WalkthroughStep, ai_on: bool) -> None:
        self._hooks_bar.populate(
            self._spec.label("hooks_heading", "Interactive shortcuts (optional)"),
            step.hooks,
            ai_on,
            self._spec.label("show_where_hint", "Highlights the control without locking you in."),
            self._spec.label("hook_ai_required", "Enable a model in AI Setup to use this shortcut."),
            self.trigger_hook,
        )

    def trigger_hook(self, hook: WalkthroughHook) -> bool:
        """Run one optional interactive spotlight hook."""
        step = self.current_step
        base = f"walkthrough.{step.id}.{hook.id}"
        steps = [TutorialStep(id=base, target_id=hook.target_id,
                              text=hook.spotlight_text or f"**{step.title}**\n\n{hook.label}",
                              before_actions=list(hook.before_actions), advance_condition=hook.advance)]
        steps += [TutorialStep(id=f"{base}.then{n}", target_id=f.target_id, text=f.text, advance_condition=f.advance)
                  for n, f in enumerate(hook.then)]
        return self._start_guide(steps)

    def _run_spotlight(
        self, step_id: str, target_id: str, text: str, before_actions: list[dict]
    ) -> bool:
        if not target_id:
            return False
        return self._start_guide([TutorialStep(id=step_id, target_id=target_id, text=text,
                                               before_actions=before_actions)])

    def _start_guide(self, steps: list) -> bool:
        """Highlights only: docks and tabs the steps need become "click here" steps (core/help/guidance.py)."""
        if self._engine is None:
            self._set_status(self._spec.label("show_where_unavailable", "{reason}").format(reason="Help overlay unavailable."))
            return False
        self._set_status("")
        self._spotlight_pending = True
        ok = self._engine.start_steps(steps, title=self._spec.title, tutorial_id=f"_guide.{steps[0].id}")
        if not ok:
            self._spotlight_pending = False
            self._set_status(self._spec.label("show_where_unavailable", "{reason}").format(reason="Could not start spotlight."))
        return ok

    def _update_progress_bar(self) -> None:
        total_steps = max(1, len(self._spec.steps))
        self._progress_bar.setMaximum(total_steps)
        self._progress_bar.setValue(total_steps if self._completed else self._step_index + 1)

    def _save_state(self) -> None:
        if self._progress is not None:
            self._progress.save_walkthrough_state(
                self._spec.id, self._step_index, list(self._checked_ids), self._completed
            )

    def _is_ai_enabled(self) -> bool:
        llm = getattr(self._ctx, "llm_manager", None)
        return True if llm is None else bool(getattr(llm, "ai_enabled", True))

    def _set_status(self, message: str) -> None:
        self._status_lbl.setText(message)
        self._status_lbl.setVisible(bool(message))

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def go_next(self) -> None:
        self._set_status("")
        if self._step_index < len(self._spec.steps) - 1:
            self._step_index += 1
        else:
            self._completed = True
        self._save_state()
        self._render_step()

    def go_prev(self) -> None:
        self._set_status("")
        if self._step_index > 0:
            self._step_index -= 1
            self._save_state()
            self._render_step()

    def go_to_step(self, index: int) -> None:
        if 0 <= index < len(self._spec.steps):
            self._set_status("")
            self._step_index = index
            self._save_state()
            self._render_step()

    def show_where(self) -> bool:
        """Spotlight the current step's first available hook or primary anchor."""
        step = self.current_step
        if step.hooks:
            ai_on = self._is_ai_enabled()
            pick = next((h for h in step.hooks if ai_on or not h.ai_only), step.hooks[0])
            return self.trigger_hook(pick)
        return self._run_spotlight(
            step_id=f"walkthrough.{step.id}",
            target_id=step.target_id,
            text=f"**{step.title}**\n\n{step.habit or step.body[:220]}",
            before_actions=list(step.before_actions),
        )

    def reset_progress(self) -> None:
        self._step_index = 0
        self._checked_ids.clear()
        self._completed = False
        self._set_status("")
        if self._progress is not None:
            self._progress.reset_walkthrough_state(self._spec.id)
        self._render_step()

    def _confirm_reset(self) -> None:
        reply = QMessageBox.question(
            self,
            self._spec.label("reset_title", "Reset Walkthrough"),
            self._spec.label("reset_confirm", "Reset saved step and checklist ticks?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.reset_progress()

    # ------------------------------------------------------------------
    # Slots & lifecycle
    # ------------------------------------------------------------------

    def _on_jump_changed(self, index: int) -> None:
        if index != self._step_index:
            self.go_to_step(index)

    def _on_check_toggled(self, key: str, checked: bool) -> None:
        if checked:
            self._checked_ids.add(key)
        else:
            self._checked_ids.discard(key)
        self._save_state()
        self._refresh_checklist_header(self.current_step)

    def _on_spotlight_failed(self, _tid: str, reason: str) -> None:
        if not self._spotlight_pending:
            return
        self._spotlight_pending = False
        self._set_status(self._spec.label("show_where_unavailable", "{reason}").format(reason=reason))

    def _on_spotlight_ended(self, _tid: str) -> None:
        self._spotlight_pending = False

    def _on_ai_changed(self, _available: bool) -> None:
        self._render_step()

    def _bind_shortcuts(self) -> None:
        if self._keys_bound:
            return
        keys = getattr(self._ctx, "keybinding_registry", None)
        if keys is None or not hasattr(keys, "bind"):
            return
        for key_id, slot in (
            ("app.walkthrough_show_where", self.show_where),
            ("app.walkthrough_next", self.go_next),
            ("app.walkthrough_prev", self.go_prev),
        ):
            try:
                keys.bind(key_id, slot, self)
            except Exception:
                log.debug("Walkthrough: failed binding %s", key_id)
        self._keys_bound = True

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._bind_shortcuts()

    def _connect_signals(self) -> None:
        if self._engine is not None:
            self._engine.tutorial_failed.connect(self._on_spotlight_failed)
            self._engine.tutorial_completed.connect(self._on_spotlight_ended)
            self._engine.tutorial_cancelled.connect(self._on_spotlight_ended)
        if self._bus is not None and hasattr(self._bus, "ai_availability_changed"):
            self._bus.ai_availability_changed.connect(self._on_ai_changed)

    def _cleanup(self) -> None:
        pairs = (
            (self._engine, "tutorial_failed", self._on_spotlight_failed),
            (self._engine, "tutorial_completed", self._on_spotlight_ended),
            (self._engine, "tutorial_cancelled", self._on_spotlight_ended),
            (self._bus, "ai_availability_changed", self._on_ai_changed),
        )
        for owner, name, slot in pairs:
            sig = getattr(owner, name, None)
            if sig is not None:
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass

    def update_theme(self, _theme=None) -> None:
        """Re-apply palette-derived tints after a theme change."""
        self._disclaimer_card.refresh_style(QPalette.ColorRole.Mid)
        if self._example_card is not None:
            self._example_card.refresh_style(QPalette.ColorRole.Mid)
        QTimer.singleShot(0, self, self._render_step)        # dropped if the panel is closed first
