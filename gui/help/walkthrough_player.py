"""
gui/help/walkthrough_player.py

Plays one guided walkthrough in the dock: shows the step, highlights controls on request, and
notices when the step is done. It never opens docks, clicks or changes research data itself.

All wording comes from the walkthrough's YAML file. Colours come from Qt ``palette()`` roles, so
the page follows light, dark and custom themes.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QMessageBox, QVBoxLayout, QWidget

from core.events.domains.help_events import HelpIntent, HelpPayload
from core.help.completion_watcher import CompletionWatcher
from core.help.markup import LINK
from core.help.walkthrough_conditions import EXAMPLE_OPEN, PROJECT_OPEN
from core.help.walkthrough_guides import hook_guide, step_guide
from core.help.walkthrough_models import (
    ANY_PROJECT, EXAMPLE_PROJECT, WalkthroughHook, WalkthroughSpec, WalkthroughStep,
)
from core.help.walkthrough_session import WalkthroughSession
from core.models.capability_models import join_words
from gui.components.capability_gate import capability_state
from gui.help.help_links import follow_link
from gui.help.walkthrough_player_view import PlayerView

AI = "ai.chat"
CONTEXT_NOTES = {
    ANY_PROJECT: (PROJECT_OPEN, "Open a project first", "This walkthrough works in a project. Create or open one with "
                                                        "**Project** in the toolbar; your place here is kept."),
    EXAMPLE_PROJECT: (EXAMPLE_OPEN, "Open the example project first", "This walkthrough uses the example project. Open it from "
                                                                          "**Help** → **Welcome Center**."),
}


class WalkthroughPlayer(QWidget):
    list_requested = Signal()

    def __init__(self, app_context, spec: WalkthroughSpec, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._ctx, self._spec = app_context, spec
        self._hs = getattr(app_context, "help_service", None)
        self._engine = getattr(self._hs, "tutorial_engine", None)
        self._targets = getattr(self._hs, "ui_target_registry", None)
        self._bus = getattr(app_context, "bus", None)
        self._hints_open = 0
        self._shown = False
        self._copy = self._open_copy()              # the example copy this progress belongs to
        self.blocked = False                        # the step on screen needs something that is not here
        self._guiding = False                       # a highlight this page started is on screen
        self._ai_matters = any(step.ai_off_note or any(hook.ai_only for hook in step.hooks) for step in spec.steps)
        self.session = WalkthroughSession(spec, getattr(self._hs, "progress_store", None), self)
        self.watcher = CompletionWatcher(self._targets, self._bus, self)
        self.view = PlayerView(app_context, spec, self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)
        self._connect()
        self._show_step()

    # ------------------------------------------------------------- wiring

    def _connect(self) -> None:
        view = self.view
        view.list_button.clicked.connect(self.list_requested)
        view.jump.currentIndexChanged.connect(self.go_to_step)
        view.show_where.clicked.connect(self.show_where)
        view.prev.clicked.connect(self.go_prev)
        view.next.clicked.connect(self.go_next)
        view.skip.clicked.connect(self.skip)
        view.reset.clicked.connect(self._confirm_reset)
        view.other_way.clicked.connect(self._take_other_way)
        view.help_button.clicked.connect(self._open_help)
        view.show_object.clicked.connect(self._show_object)
        view.hint_button.clicked.connect(self._open_hint)
        view.go_on.clicked.connect(lambda: self._follow_link(self._go_on_to))
        for text in (view.step_body, view.tip, view.hints, view.missing_text):
            text.linkActivated.connect(self._follow_link)
        self.session.step_changed.connect(self._show_step)
        self.session.progress_changed.connect(self._show_progress)
        self.session.finished.connect(self._finished)
        self.watcher.done.connect(self._step_was_done)
        if self._engine is not None:
            self._engine.tutorial_failed.connect(self._on_guide_failed)
            self._engine.tutorial_completed.connect(self._on_guide_ended)
            self._engine.tutorial_cancelled.connect(self._on_guide_ended)
        for owner, name in ((getattr(self._ctx, "capability_service", None), "changed"), (self._bus, "project_loaded"),
                            (getattr(self._ctx, "example_project_service", None), "changed")):
            signal = getattr(owner, name, None)
            if signal is not None:
                signal.connect(self._surroundings_changed)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._shown = True
        if not self.watcher.armed:                  # watching goes on while another tab covers this panel:
            self._watch()                           # that is where the user does what the step asks

    def shutdown(self) -> None:
        """Called before the page is replaced, and when the panel is closed."""
        self._shown = False
        self.watcher.disarm()
        self._stop_guide()

    # ------------------------------------------------------------- showing

    @property
    def current_step(self) -> WalkthroughStep:
        return self.session.step

    @property
    def current_step_index(self) -> int:
        return self.session.index

    def _show_step(self) -> None:
        self._set_status("")
        self._hints_open = 0
        self._render_step()
        self.view.scroll.verticalScrollBar().setValue(0)
        self._watch()

    def _surroundings_changed(self, *_args) -> None:
        if self._spec.context == EXAMPLE_PROJECT and self._open_copy() != self._copy:
            self._copy = self._open_copy()
            self.session.reload()                   # each copy has its own place
        else:
            self._render_step()

    def _open_copy(self) -> str:
        service = getattr(self._ctx, "example_project_service", None)
        return str(service.open_copy() or "") if service is not None else ""

    def _render_step(self) -> None:
        step, view, spec, index = self.session.step, self.view, self._spec, self.session.index
        view.counter.setText(spec.label("progress_fmt", "Step {current} of {total}").format(
            current=index + 1, total=len(spec.steps)))
        view.jump.blockSignals(True)
        view.jump.setCurrentIndex(index)
        view.jump.blockSignals(False)
        for card in view.intro_cards:
            card.setVisible(index == 0)
        view.step_title.setText(f"<h3 style='margin:0;'>{step.title}</h3>")
        view.step_body.setText(step.body)
        view.habit_box.set_content(spec.label("habit_heading", "Research habit"), step.habit)
        view.contradiction_box.set_content(spec.label("contradiction_heading", "Look for contradictions"),
                                           step.contradiction_tip)
        view.loop_box.set_content(spec.label("loop_heading", "Continuing research loop"), step.loop_note,
                                  role=QPalette.ColorRole.Mid)
        view.tip.setVisible(bool(step.tip))
        view.tip.setText(f"**{spec.label('tip_heading', 'Tip')}:** {step.tip}")
        view.help_button.setVisible(bool(step.help))
        self._render_needs(step)
        self._render_hints(step)
        self._check_boxes = view.fill_checklist(step.checklist, self.session.is_checked, self.session.set_checked)
        self._render_guides(step)
        self._render_go_on(step)
        self._show_progress()

    def _render_go_on(self, step: WalkthroughStep) -> None:
        """The first walkthrough the last step links to also gets a button beside Finish."""
        registry = getattr(self._hs, "walkthroughs", None)
        links = [target for kind, target in LINK.findall(step.body) if kind == "tutorial"] if self.session.is_last else []
        spec = next(filter(None, (registry.get(target) for target in links)), None) if registry is not None else None
        self._go_on_to = f"tutorial:{spec.id}" if spec is not None else ""
        self.view.go_on.setVisible(spec is not None)
        self.view.go_on.setToolTip(spec.title if spec is not None else "")

    def _follow_link(self, address: str) -> None:
        if address.startswith("tutorial:") and self.session.is_last:
            self.go_next()                          # going on from the last step finishes this walkthrough
        follow_link(self._ctx, address, self)

    def _render_hints(self, step: WalkthroughStep) -> None:
        shown, view = step.hints[:self._hints_open], self.view
        view.hints.setText("\n\n".join(f"**Hint {number}:** {hint}" for number, hint in enumerate(shown, start=1)))
        view.hints.setVisible(bool(shown))
        view.hint_button.setVisible(len(shown) < len(step.hints))
        view.hint_button.setText("Show another hint" if shown else "Show a hint")

    def _open_hint(self) -> None:
        self._hints_open += 1
        self._render_hints(self.session.step)

    def _needs_line(self, step: WalkthroughStep, states: list) -> str:
        """Models and internet apart: an installed model works offline, and a browser needs no model."""
        parts = []
        wanted = {item.by_name: item.met for state in states for item in state.requirements}
        if wanted:
            parts.append("Needs: " + "; ".join(f"{name} ({'ready' if met else 'not set up'})" for name, met in wanted.items()))
        elif step.required:                                 # never "none" because it could not be found out
            parts.append("Needs something from AI Setup")
        elif step.needs is not None:
            parts.append("No models needed")
        if step.internet:
            parts.append("Internet needed")
        return " · ".join(parts)

    def _render_needs(self, step: WalkthroughStep) -> None:
        """What is missing for this walkthrough or step, and the way round it."""
        view = self.view
        missing = [state for state in (capability_state(self._ctx, item) for item in self._spec.requires)
                   if state is not None and not state.available]
        view.needs.show_state(missing[0] if missing else None)
        condition, heading, note = CONTEXT_NOTES.get(self._spec.context, ("", "", ""))
        unmet = condition and self._targets is not None and not self._targets.is_met(condition)
        view.context_box.set_content(heading, note if unmet else "")
        ai_on = self._ai_on()
        view.ai_badge.setVisible(self._ai_matters and not ai_on)
        view.ai_off_box.set_content(self._spec.label("ai_off_badge", "AI is off — manual workflow shown"),
                                    "" if ai_on else step.ai_off_note, role=QPalette.ColorRole.Mid)
        without = step.without
        state = capability_state(self._ctx, without.capability) if without is not None else None
        blocked = state is not None and not state.available
        needed = [found for found in (capability_state(self._ctx, name) for name in step.required) if found is not None]
        view.step_needs.setText(self._needs_line(step, needed))
        view.step_needs.setVisible(bool(view.step_needs.text()))
        absent = next((found for found in needed if not found.available), None)
        self.blocked = blocked
        if blocked or absent is not None:
            view.missing.show_state(state if blocked else absent)
        else:
            self._say_ready(step, [*needed, *([state] if state is not None else [])])
        view.missing_text.setText(without.text if blocked else "")
        view.missing_text.setVisible(bool(blocked and without.text))
        # The way without a model is open to everybody, also to those who have one.
        view.other_way.setVisible(without is not None and bool(without.go_to))
        if without is not None:
            view.other_way.setText(without.label or "Do it another way")

    def _say_ready(self, step: WalkthroughStep, states: list) -> None:
        """Somebody who has the model still learns that the step uses it, and where models are managed."""
        names = join_words([item.by_name for state in states for item in state.requirements])
        if not names:
            self.view.missing.show_state(None)
        elif step.required:                                 # the line above names them already
            self.view.missing.show_ready("Installed and ready on this computer.")
        elif step.without is not None and not step.without.go_to:
            self.view.missing.show_ready(f"Works better with {names}. Installed and ready on this computer.")
        else:
            self.view.missing.show_ready(f"This uses {names}. Installed and ready on this computer.")

    def _render_guides(self, step: WalkthroughStep) -> None:
        spec, view = self._spec, self.view
        view.hooks_bar.populate(
            spec.label("hooks_heading", "Interactive shortcuts (optional)"), step.hooks, self._ai_on(),
            spec.label("show_where_hint", "Highlights the control without locking you in."),
            spec.label("hook_ai_required", "Enable a model in AI Setup to use this shortcut."), self.trigger_hook)
        view.show_where.setVisible(bool(step.target_id) and not step.hooks)
        view.show_where.setText(step.show_where_label or spec.label("show_where", "Show me where"))

        example = getattr(self._ctx, "example_project_service", None)
        view.show_object.setVisible(bool(step.object) and example is not None and example.is_open())
        if step.object and example is not None:
            view.show_object.setText(f"Show {example.label(step.object)}")

    def _show_object(self) -> None:
        from gui.help.example_objects import show_object
        show_object(self._ctx, self.session.step.object, self, self._set_status)

    def _show_progress(self) -> None:
        """What changes when something is done or ticked; the page keeps its place."""
        step, spec, view, session = self.session.step, self._spec, self.view, self.session
        done, waits = session.is_done(), bool(step.done_when.routes)
        view.done_mark.setVisible(done and waits)
        view.progress.setValue(view.progress.maximum() if session.progress.completed else session.done_count)
        view.prev.setEnabled(session.index > 0)
        last = spec.label("finish", "Finish") if session.is_last else spec.label("next", "Next →")
        view.next.setText(spec.label("did_this", "I did this") if waits and not done else last)
        view.skip.setVisible(waits and not done and step.skippable)
        ticked = sum(session.is_checked(item.id) for item in step.checklist)
        counts = spec.label("checklist_progress_fmt", "{done}/{total} checked").format(
            done=ticked, total=len(step.checklist))
        view.check_header.setText(f"<b>{spec.label('checklist_heading', 'Try this')}</b> ({counts})")
        view.completed_box.set_content(
            spec.label("completed_title", "Walkthrough finished"),
            spec.label("completed_body", spec.outcome or "You reached the end. Start it again whenever you like.")
            if session.progress.completed and session.is_last else "")

    def _ai_on(self) -> bool:
        state = capability_state(self._ctx, AI)
        return state is None or state.available

    def _set_status(self, message: str) -> None:
        self.view.status.setText(message)
        self.view.status.setVisible(bool(message))

    # ------------------------------------------------------------- doing a step

    def _watch(self) -> None:
        if self._shown and self._targets is not None and not self.session.is_done():
            self.watcher.arm(self.session.step.done_when)
        else:
            self.watcher.disarm()

    def _step_was_done(self) -> None:
        if self._guiding and self._engine is not None:
            self._engine.note_done()                # its last text stays until the user has read it
        self.session.mark_done()

    def go_next(self) -> None:
        self._stop_guide()
        self.session.next()

    def skip(self) -> None:
        self._stop_guide()
        self.session.next(done=False)

    def go_prev(self) -> None:
        self._stop_guide()
        self.session.back()

    def go_to_step(self, index: int) -> None:
        self._stop_guide()
        self.session.go_to(index)

    def _take_other_way(self) -> None:
        without = self.session.step.without
        if without is not None and without.go_to:
            self.session.go_to_step(without.go_to)

    def _open_help(self) -> None:
        self._bus.help_action_requested.emit(HelpIntent.SHOW_TOPIC, HelpPayload(topic_id=self.session.step.help))

    def _finished(self, walkthrough_id: str) -> None:
        announce = getattr(self._hs, "walkthrough_finished", None)
        if announce is not None:
            announce(walkthrough_id)

    def reset_progress(self) -> None:
        self._stop_guide()
        self.session.reset()

    def _confirm_reset(self) -> None:
        reply = QMessageBox.question(
            self, self._spec.label("reset_title", "Reset walkthrough"),
            self._spec.label("reset_confirm", "Clear your place, the steps done and the ticks in this walkthrough? "
                                              "Your research is not touched."),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            self.reset_progress()

    # ------------------------------------------------------------- highlighting

    def show_where(self) -> bool:
        """Highlight the control of this step: its first shortcut that works now, or its own target."""
        step = self.session.step
        if step.hooks:
            return self.trigger_hook(next((h for h in step.hooks if self._ai_on() or not h.ai_only), step.hooks[0]))
        return self._start_guide(step_guide(step))

    def trigger_hook(self, hook: WalkthroughHook) -> bool:
        return self._start_guide(hook_guide(self.session.step, hook))

    def _start_guide(self, steps: list) -> bool:
        """Highlights only: docks and tabs the steps need become "click here" steps (core/help/guidance.py)."""
        if not steps:
            return False
        self._set_status("")
        self._guiding = True
        if self._engine is not None and self._engine.start_steps(
                steps, title=self._spec.title, tutorial_id=f"_guide.{steps[0].id}"):
            return True
        self._guiding = False
        self._unavailable("The highlight could not start.")
        return False

    def _stop_guide(self) -> None:
        if self._guiding and self._engine is not None:
            self._engine.cancel()
        self._guiding = False

    def _on_guide_failed(self, _tid: str, reason: str) -> None:
        if self._guiding:
            self._guiding = False
            self._unavailable(reason)

    def _on_guide_ended(self, _tid: str) -> None:
        self._guiding = False

    def _unavailable(self, reason: str) -> None:
        self._set_status(self._spec.label("show_where_unavailable", "That control is not on screen: {reason}")
                         .format(reason=reason))

    def update_theme(self, _theme=None) -> None:
        """Re-apply palette-derived tints after a theme change."""
        for card in self.view.intro_cards:
            card.refresh_style(QPalette.ColorRole.Mid)
        QTimer.singleShot(0, self, self._render_step)        # dropped if the page is closed first
