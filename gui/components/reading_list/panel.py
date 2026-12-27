"""Reading list tab: concepts in, reading ranges, sources to find and matches out.

Everything that reads the project runs off the Qt thread on ``ArtifactTaskRunner``s
(build, saved lists, research focuses, scratchpad), each on its own runner so one
never cancels another. Results are ephemeral until saved. The scope follows the
Intelligence dock's source picker.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHBoxLayout, QInputDialog, QLabel, QMenu, QMessageBox, QPushButton, QScrollArea, QTabWidget,
                               QVBoxLayout, QWidget)

from gui.components.capability_gate import CapabilityGate
from gui.components.action_tooltips import tooltip
from gui.components.flow_layout import FlowLayout
from gui.components.artifact_actions import bind_artifact_action
from gui.components.artifact_source_navigator import ArtifactSourceNavigator
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.components.reading_list.cards import MatchGroup, RangeCard, SourceCard, clear_layout, empty_label
from gui.components.reading_list.concept_boxes import ConceptBoxes
from gui.components.reading_list.filters import ReadingListFilters
from gui.components.reading_list.todo_requests import (list_todo_request, range_todo_request,  # noqa: F401
                                                       source_todo_request)
from gui.icons import with_icon

MOUNT = "toolbar:intelligence:reading_list"
INTRO = ("Add the concepts you are researching. Papyrus finds the shortest stretches that cover the most of them, "
         "and cited works worth finding. Nothing is saved until you press Save.")


def place_text(hit: Dict[str, Any], titles: Dict[str, str]) -> str:
    unit, kind = hit.get("unit"), hit.get("unit_kind")
    if unit is None:
        where = "unplaced"
    elif kind == "minute":
        where = f"{unit}:00"
    elif kind == "pseudo_page":
        where = f"≈p. {unit + 1}"
    else:
        where = f"PDF p. {unit + 1}"
    return f"{titles.get(hit.get('source_id'), '')} {where}".strip()


class ReadingListPanel(QWidget):
    def __init__(self, ctx, dock=None, parent=None) -> None:
        super().__init__(parent)
        self.ctx, self.dock = ctx, dock
        self.result: Dict[str, Any] = {}
        self._saved_token, self._focused_card = "", None
        self._saved_meta = ("", "")            # (id, name) of the saved list on show, for the whole-list to-do
        self._runners = {}
        for name, service in (("build", "reading_list_service"), ("store", "reading_list_service"),
                              ("focus", "research_focus_service")):
            runner = ArtifactTaskRunner(ctx, self, service_name=service)
            runner.completed.connect(getattr(self, f"_{name}_done"))
            runner.failed.connect(self._failed)
            self._runners[name] = runner
        self._build()
        self.navigator = ArtifactSourceNavigator(ctx, self.status.setText, self)
        self._tips = {"jump": tooltip(ctx, "intelligence.jump_to_source", "Jump to Source"),
                      "add_to_find": tooltip(ctx, "intelligence.reading_list.add_to_find", "Add to To-do"),
                      "add_range": tooltip(ctx, "intelligence.reading_list.add_range", "Add Range to To-do")}
        from gui.components.todo_add import register_selection_provider
        register_selection_provider(self, self._todo_selection)
        bus = getattr(ctx, "bus", None)
        self._clearing = getattr(bus, "project_clearing_started", None)
        if self._clearing is not None:
            self._clearing.connect(self._project_clearing)

    # ----------------------------------------------------------------- build
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        intro = QLabel(INTRO, self)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.boxes = ConceptBoxes(self)
        self.boxes.star_requested.connect(self._star)
        self.boxes.todo_requested.connect(self._concept_todo)
        layout.addWidget(self.boxes)
        self.meaning_gate = CapabilityGate(self.ctx, "search.meaning", parent=self, on_change=self._apply_meaning)
        layout.addWidget(self.meaning_gate.notice)
        row = FlowLayout()                     # button rows wrap in a narrow dock
        for attr, identity, label, method in (
                ("add_button", "add_concept", "+ Concept", self.add_concept),
                ("focus_button", "load_focuses", "Load focuses", self.load_focuses)):
            row.addWidget(self._button(attr, identity, label, method))
        layout.addLayout(row)
        self.filters = ReadingListFilters(self)
        layout.addWidget(self.filters)
        actions = FlowLayout()
        for attr, identity, label, method in (
                ("run_button", "run", "Build list", self.run), ("cancel_button", "cancel", "Cancel", self.cancel),
                ("save_button", "save", "Save…", self.save), ("open_button", "open", "Open saved…", self.open_saved),
                ("clear_button", "clear", "Clear", self.clear),
                ("todo_list_button", "add_list", "List to To-do", self.add_list_to_todo)):
            actions.addWidget(self._button(attr, identity, label, method))
        bind_artifact_action(self.ctx, self, "intelligence.reading_list.add_to_find", "Add Source to To-do",
                             self.add_focused_to_find, MOUNT)
        bind_artifact_action(self.ctx, self, "intelligence.reading_list.add_range", "Add Range to To-do",
                             self.add_focused_range, MOUNT)
        layout.addLayout(actions)
        self.cancel_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self.todo_list_button.setEnabled(False)
        status_row = QHBoxLayout()
        self.status = QLabel("", self)
        self.status.setWordWrap(True)
        status_row.addWidget(self.status, 1)
        layout.addLayout(status_row)
        # Notes about this result (capped matches, saved-list staleness). Unindexed
        # sources are reported by the app-wide "Index now" toast instead.
        self.banner = QLabel("", self)
        self.banner.setWordWrap(True)
        self.banner.setVisible(False)
        layout.addWidget(self.banner)
        self.results = QTabWidget(self)
        self.results.setDocumentMode(True)
        self.sections = {}
        for key, title in (("ranges", "Reading ranges"), ("sources", "Sources to find"), ("matches", "Matches")):
            area = QScrollArea(self.results)
            area.setWidgetResizable(True)
            body = QWidget(area)
            body_layout = QVBoxLayout(body)
            body_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
            area.setWidget(body)
            self.results.addTab(area, title)
            self.sections[key] = (body, body_layout, title)
        layout.addWidget(self.results, 1)

    def _button(self, attr: str, identity: str, label: str, method) -> QPushButton:
        button = QPushButton(label, self)
        bind_artifact_action(self.ctx, self, f"intelligence.reading_list.{identity}", label, method, MOUNT, button)
        button.setText(label)
        button.clicked.connect(method)
        setattr(self, attr, button)
        return button

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_meaning()

    def _apply_meaning(self) -> None:
        state = self.meaning_gate.state
        self.boxes.set_general_available(self.meaning_gate.available, state.message if state else "")

    # ------------------------------------------------------------- commands
    def add_concept(self) -> None:
        if self.boxes.add_row() is None:
            with_icon(self.status, "", "At most 12 concepts at once.")

    def load_focuses(self) -> None:
        self._runners["store"].start("focus_terms")

    def request(self) -> Dict[str, Any]:
        scope = getattr(self.dock, "scope", None)
        source_id = scope.currentData() if scope is not None else ""
        return {"terms": self.boxes.terms(), **self.filters.values(), "source_ids": [source_id] if source_id else []}

    def run(self) -> None:
        request = self.request()
        if not request["terms"]:
            with_icon(self.status, "", "Add at least one concept first.")
            return
        self._saved_meta = ("", "")
        self._runners["build"].start("build", request=request)
        with_icon(self.status, "", "Building the reading list…")
        self.run_button.setEnabled(False)
        self.cancel_button.setEnabled(True)

    def cancel(self) -> None:
        self._runners["build"].cancel()
        self._idle("Cancelled.")

    def clear(self) -> None:
        self.boxes.set_terms([])
        self.result = {}
        self._render({})
        self.banner.setVisible(False)
        self.save_button.setEnabled(False)
        self.todo_list_button.setEnabled(False)
        self._saved_meta = ("", "")
        with_icon(self.status, "", "")

    def save(self) -> None:
        if not self.result:
            return
        terms = [t["text"] for t in self.result.get("request", {}).get("terms") or []]
        dialog = QInputDialog(self)
        dialog.setWindowTitle("Save reading list")
        dialog.setLabelText("Name:")
        dialog.setTextValue(", ".join(terms)[:80])
        manager = getattr(self.ctx, "dialog_manager", None)
        accepted = manager.exec_modal(dialog) if manager is not None else dialog.exec()
        name = dialog.textValue().strip()
        if accepted and name:
            self._runners["store"].start("save_list", name=name, request=self.result["request"], result=self.result,
                                         expected_token=self._saved_token)

    def open_saved(self) -> None:
        self._runners["store"].start("list_saved")

    def _todo_selection(self):
        """For the Add Selection to To-do shortcut: the focused range or source card."""
        card, terms = self._focused_card, [t["text"] for t in (self.result.get("request") or {}).get("terms") or []]
        if isinstance(card, RangeCard):
            return range_todo_request(card.data, terms)
        if isinstance(card, SourceCard):
            return source_todo_request(card.data, terms, self.result.get("source_titles") or {})
        return None

    def add_focused_range(self) -> None:
        card = self._focused_card
        if isinstance(card, RangeCard):
            self._add_range(card.data)
        else:
            with_icon(self.status, "", "Select a reading range first.")

    def add_list_to_todo(self, interactive: bool = False) -> None:
        """The whole list as one to-do with its ranges and sources under it; adding it again offers the new ones."""
        if not self.result:
            with_icon(self.status, "", "Build a reading list first.")
            return
        from PySide6.QtWidgets import QApplication
        shift = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        saved_id, name = self._saved_meta
        self._send(list_todo_request(self.result, saved_id=saved_id, saved_name=name), bool(interactive) or shift)

    def add_focused_to_find(self) -> None:
        card = self._focused_card
        if isinstance(card, SourceCard):
            self._add_to_find(card.data)
        else:
            with_icon(self.status, "", "Select a recommended source first.")

    # -------------------------------------------------------------- results
    def _build_done(self, _operation: str) -> None:
        result, self._runners["build"].result = self._runners["build"].result or {}, None
        self.result = result
        self._show_notices(result)
        self._render(result)
        self._idle(f"{len(result.get('ranges') or [])} ranges and {len(result.get('sources') or [])} sources "
                   f"from {result.get('scope', {}).get('sources', 0)} source(s) in {result.get('seconds', 0):.1f} s.")
        self.save_button.setEnabled(True)
        self.todo_list_button.setEnabled(True)

    def _show_notices(self, result: Dict[str, Any]) -> None:
        """Notes about this result, such as capped word matches."""
        text = " ".join(note for note in result.get("notes") or [] if note)
        self.banner.setText(text)
        self.banner.setVisible(bool(text))

    def _render(self, result: Dict[str, Any]) -> None:
        terms = [t["text"] for t in (result.get("request") or {}).get("terms") or []]
        titles = result.get("source_titles") or {}
        self._focused_card = None
        builders = {
            "ranges": lambda body: [RangeCard(w, terms, self._tips, body) for w in result.get("ranges") or []],
            "sources": lambda body: [SourceCard(r, terms, self._tips, body) for r in result.get("sources") or []],
            "matches": lambda body: [MatchGroup(m, lambda h: place_text(h, titles), body) for m in result.get("matches") or []],
        }
        empty = {"ranges": "No range covers your concepts yet. Lower the similarity, widen the span, or tick General.",
                 "sources": "No cited work matches these concepts in the sources in scope.",
                 "matches": "Build the list to see what matched each concept."}
        for index, (key, (body, layout, title)) in enumerate(self.sections.items()):
            clear_layout(layout)
            widgets = builders[key](body) if result else []
            for widget in widgets:
                widget.jump_requested.connect(self.navigator.navigate)
                if hasattr(widget, "focused"):
                    widget.focused.connect(self._card_focused)
                if isinstance(widget, SourceCard):
                    widget.add_requested.connect(self._add_to_find)
                elif isinstance(widget, RangeCard):
                    widget.add_requested.connect(self._add_range)
                layout.addWidget(widget)
            if not widgets:
                layout.addWidget(empty_label(empty[key], body))
            self.results.setTabText(index, f"{title} ({len(widgets)})" if result else title)

    def _card_focused(self, card) -> None:
        self._focused_card = card

    def _store_done(self, operation: str) -> None:
        result, self._runners["store"].result = self._runners["store"].result, None
        if operation == "focus_terms":
            if result:
                self.boxes.set_terms(result)
                with_icon(self.status, "", f"Loaded {len(result)} research focus(es).")
            else:
                with_icon(self.status, "", "No research focuses yet: star entities in People & Places, or use ★ beside a concept.")
        elif operation == "list_saved":
            self._saved_token = (result or {}).get("token", "")
            self._show_saved_menu((result or {}).get("lists") or [])
        elif operation == "open_saved":
            self._show_saved(result or {})
        elif operation == "save_list":
            with_icon(self.status, "", f"Saved “{(result or {}).get('name', '')}”.")
            self._saved_meta = ((result or {}).get("id", ""), (result or {}).get("name", ""))
            self._saved_token = ""
        elif operation == "delete_saved":
            with_icon(self.status, "", "Deleted the saved list.")

    def _show_saved_menu(self, lists) -> None:
        if not lists:
            with_icon(self.status, "", "No saved reading lists yet.")
            return
        menu = QMenu(self)
        for item in lists:
            action = menu.addAction(f"{item['name']} — {', '.join(t or '' for t in item.get('terms') or [])[:60]}")
            action.setToolTip(f"Saved {item.get('saved_at', '')}")
            action.triggered.connect(lambda _=False, list_id=item["id"]: self._runners["store"].start(
                "open_saved", list_id=list_id))
        remove = menu.addMenu("Delete a saved list")
        for item in lists:
            remove.addAction(item["name"]).triggered.connect(
                lambda _=False, list_id=item["id"], name=item["name"]: self._delete_saved(list_id, name))
        menu.popup(self.open_button.mapToGlobal(self.open_button.rect().bottomLeft()))

    def _delete_saved(self, list_id: str, name: str) -> None:
        box = QMessageBox(QMessageBox.Icon.Question, "Delete saved reading list",
                          f"Delete the saved reading list “{name}”? This cannot be undone.",
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        manager = getattr(self.ctx, "dialog_manager", None)
        if (manager.exec_modal(box) if manager is not None else box.exec()) == QMessageBox.StandardButton.Yes:
            self._runners["store"].start("delete_saved", list_id=list_id, expected_token=self._saved_token)

    def _show_saved(self, item: Dict[str, Any]) -> None:
        result = item.get("result") or {}
        request = item.get("request") or result.get("request") or {}
        self.boxes.set_terms(request.get("terms") or [])
        self.filters.set_values(request)
        self.result = result
        self._render(result)
        notes = []
        if item.get("stale"):
            notes.append("The project changed since this list was saved: press Build list to update it.")
        if item.get("model_changed"):
            notes.append("It was built with another embedding model.")
        if result.get("trimmed"):
            notes.append("Matches were not kept because the list was large; ranges and sources were.")
        self.banner.setText(" ".join(notes))
        self.banner.setVisible(bool(notes))
        self.save_button.setEnabled(True)
        self.todo_list_button.setEnabled(bool(result))
        self._saved_meta = (item.get("id", ""), item.get("name", ""))
        with_icon(self.status, "", f"Opened “{item.get('name', '')}” (saved {item.get('saved_at', '')}).")

    # ------------------------------------------------------- focus and pads
    def _star(self, text: str) -> None:
        self._runners["focus"].start("set_concept_focus", text=text)

    def _concept_todo(self, text: str) -> None:
        from gui.components.todo_requests import concept_request
        from PySide6.QtWidgets import QApplication
        shift = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        self._send(concept_request(text), shift)

    def _focus_done(self, _operation: str) -> None:
        result, self._runners["focus"].result = self._runners["focus"].result or {}, None
        extra = " It is now a Concept entity; its mentions appear once its sources are reprocessed." \
            if result.get("declared") else ""
        with_icon(self.status, "focus", f"“{result.get('label', '')}” is now a research focus.{extra}")

    def _add_to_find(self, rec: Dict[str, Any], interactive: bool = False) -> None:
        """Add a recommended work to the To-do list (Sources to find); the toast says where."""
        terms = [t["text"] for t in (self.result.get("request") or {}).get("terms") or []]
        self._send(source_todo_request(rec, terms, self.result.get("source_titles") or {}), interactive)

    def _add_range(self, window: Dict[str, Any], interactive: bool = False) -> None:
        terms = [t["text"] for t in (self.result.get("request") or {}).get("terms") or []]
        self._send(range_todo_request(window, terms), interactive)

    def _send(self, request: Dict[str, Any], interactive: bool) -> None:
        from gui.components.todo_add import add_to_todo
        if not add_to_todo(self.ctx, request, interactive=interactive, parent=self):
            with_icon(self.status, "", "Open a project to keep a To-do list.")

    # ------------------------------------------------------------- plumbing
    def _failed(self, error: str) -> None:
        self._idle("Cancelled." if "cancelled" in str(error).lower() else f"Could not finish: {error}")

    def _idle(self, message: str) -> None:
        with_icon(self.status, "", message)
        self.run_button.setEnabled(True)
        self.cancel_button.setEnabled(False)

    def _project_clearing(self, *_args) -> None:
        for runner in self._runners.values():
            runner.cancel()
        self.result = {}
        self._render({})
        self.banner.setVisible(False)
        self._idle("")

    def shutdown(self) -> None:
        if self._clearing is not None:
            try:
                self._clearing.disconnect(self._project_clearing)
            except (RuntimeError, TypeError):
                pass
            self._clearing = None
        for runner in self._runners.values():
            runner.shutdown()
        self.navigator.shutdown()
