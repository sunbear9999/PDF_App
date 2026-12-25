"""Selected text as an entity: say on hover and in the context menu whether it is one, open it
in the Intelligence dock, save it as one, or undo a saved name.

Lookups and writes run off the Qt thread through ``UserEntityService`` (two runners, so a new
lookup never cancels a save). A lookup starts when a selection is finished; a context menu
opened before it returns shows a placeholder that is replaced in place when the answer arrives.
"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QMenu, QToolTip

from core.services.intelligence.entities.user_names import MAX_NAME_CHARS, clean_name
from gui.components.artifact_actions import bind_artifact_action
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.components.dialogs.save_entity_dialog import SaveEntityDialog
from gui.components.entity_alias_editor import EntityAliasEditor
from gui.icons import with_icon

MAX_ENTITIES_IN_MENU = 3
STATUS_MS = 5000
LOOKUP_DELAY_MS = 300          # a text selection changes on every drag step: ask once it settles
CHECKING = "Checking saved entities…"
NOT_A_NAME = "Select a shorter name to save it as an entity."
PENDING = "Saved as {type}: it appears once its sources finish processing."


def _count(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


class SelectionEntityActions(QObject):
    """One per viewer. ``text_fn`` returns the current selection, ``path_fn`` the open source path."""

    def __init__(self, ctx, owner, text_fn: Callable[[], str], path_fn: Callable[[], str],
                 page_fn: Optional[Callable[[], Optional[int]]] = None) -> None:
        super().__init__(owner)
        self.ctx, self.owner, self._text_fn, self._path_fn = ctx, owner, text_fn, path_fn
        self._page_fn = page_fn or (lambda: None)
        self._lookups = ArtifactTaskRunner(ctx, self, service_name="user_entity_service")
        self._writes = ArtifactTaskRunner(ctx, self, service_name="user_entity_service")
        self._lookups.completed.connect(self._looked_up)
        self._lookups.failed.connect(self._lookup_failed)
        self._writes.completed.connect(self._written)
        self._writes.failed.connect(self._report)
        self._focus = ArtifactTaskRunner(ctx, self, service_name="research_focus_service")
        self._focus.completed.connect(self._focus_saved)
        self._focus.failed.connect(self._report)
        self._aliases = EntityAliasEditor(ctx, owner, self._report)
        self._text, self._result, self._open_menu, self._browser = "", None, None, None
        for name, label, callback in (("save_selection_entity", "Save selection as entity", self.save_current),
                                      ("open_selection_entity", "Open selected entity in Intelligence", self.open_current),
                                      ("selection_research_focus", "Mark selection as research focus", self.focus_current),
                                      ("selection_todo", "Add selection to To-do", self.todo_current)):
            bind_artifact_action(ctx, owner, "viewer." + name, label, callback, "toolbar:pdf_viewer")
        from gui.components.todo_add import register_selection_provider
        register_selection_provider(owner, self.todo_request)

    def watch_text_browser(self, browser) -> None:
        """Look a QTextEdit selection up once it settles; show the answer when hovering it."""
        self._browser = browser
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(LOOKUP_DELAY_MS)
        timer.timeout.connect(self.lookup)
        browser.selectionChanged.connect(timer.start)
        browser.viewport().installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        browser = self._browser
        if browser is None or event.type() != QEvent.Type.ToolTip:
            return False
        cursor = browser.textCursor()
        position = browser.cursorForPosition(event.pos()).position()
        tip = self.tooltip() if cursor.hasSelection() and cursor.selectionStart() <= position < cursor.selectionEnd() else ""
        if tip:
            QToolTip.showText(event.globalPos(), tip, watched)
            return True
        return False

    # ---------------------------------------------------------------- lookup

    def lookup(self, text: Optional[str] = None) -> None:
        name = clean_name(self._text_fn() if text is None else text)
        if name == self._text and (self._result is not None or self._lookups.busy):
            return
        self._text, self._result = name, None
        if name and len(name) <= MAX_NAME_CHARS and getattr(self.ctx, "user_entity_service", None):
            self._lookups.start("lookup_selection", text=name, path=self._path_fn() or "")

    def tooltip(self) -> str:
        """One line for hovering the selection ("" until the lookup has answered)."""
        result = self._result if self._text and self._text == clean_name(self._text_fn()) else None
        if not result:
            return ""
        entities = result.get("entities") or []
        if entities:
            first = entities[0]
            more = f" (+{len(entities) - 1} more)" if len(entities) > 1 else ""
            star = "Research focus · " if first.get("focus_rule_id") else ""
            return (f"{star}Saved entity: {first['name']} · {first['type_label']} · {_count(first['mentions'], 'mention')} "
                    f"in {_count(first['sources'], 'source')}{more}. Right-click to open it in Intelligence.")
        if result.get("declared"):
            return PENDING.format(type=result["declared"]["type_label"])
        return "Not an entity yet. Right-click → Save as entity…" if not result.get("problem") else ""

    def _looked_up(self, _operation) -> None:
        result, self._lookups.result = self._lookups.result, None
        if not isinstance(result, dict) or result.get("name") != self._text:
            return
        self._result = result
        menu, placeholder = self._open_menu or (None, None)
        if menu is not None and placeholder is not None and menu.isVisible():
            self._fill(menu, before=placeholder)
            menu.removeAction(placeholder)
            self._open_menu = None

    def _lookup_failed(self, error: str) -> None:
        menu, placeholder = self._open_menu or (None, None)
        if placeholder is not None:
            placeholder.setText("Could not check entities: " + error)
        self._open_menu = None

    # ------------------------------------------------------------------ menu

    def add_to_menu(self, menu: QMenu) -> None:
        """Append the To-do and entity sections for the current selection to ``menu``."""
        if getattr(self.ctx, "todo_service", None) is not None and self._text_fn().strip():
            menu.addSeparator()
            action = with_icon(menu.addAction("Add passage to To-do"), "todo")
            action.setToolTip("Keep this passage under Passages to follow up, as a quote that jumps back here.")
            action.triggered.connect(self.todo_current)
        if not getattr(self.ctx, "user_entity_service", None):
            return
        name = clean_name(self._text_fn())
        if not name:
            return
        menu.addSeparator()
        if len(name) > MAX_NAME_CHARS:
            menu.addAction(NOT_A_NAME).setEnabled(False)
            return
        self.lookup(name)
        if self._result is not None:
            self._fill(menu)
            return
        placeholder = menu.addAction(CHECKING)
        placeholder.setEnabled(False)
        self._open_menu = (menu, placeholder)
        menu.aboutToHide.connect(self._menu_closed)

    def _menu_closed(self) -> None:
        self._open_menu = None

    def _fill(self, menu: QMenu, before=None) -> None:
        result = self._result or {}
        actions = []
        for entity in (result.get("entities") or [])[:MAX_ENTITIES_IN_MENU]:
            action = with_icon(menu.addAction(f"Entity: {entity['name']} ({entity['type_label']}) — open in Intelligence"), "brain")
            action.setToolTip(f"{_count(entity['mentions'], 'mention')} in {_count(entity['sources'], 'source')}. "
                              "Shows it in the Intelligence dock's People & Places tab.")
            action.triggered.connect(lambda _=False, e=entity: self._reveal(e))
            actions.append(action)
            if getattr(self.ctx, "todo_service", None) is not None:
                later = with_icon(menu.addAction(f"Investigate “{entity['name']}” later (To-do)"), "todo")
                later.setToolTip("Add this entity to your To-do list under Entities to investigate.")
                later.triggered.connect(lambda _=False, e=entity: self._entity_todo(e))
                actions.append(later)
        declared = result.get("declared")
        if declared and not result.get("entities"):
            info = menu.addAction(PENDING.format(type=declared["type_label"]))
            info.setEnabled(False)
            actions.append(info)
        if declared:
            undo = with_icon(menu.addAction(f"Remove saved entity name “{result['name']}”"), "undo")
            undo.setToolTip("Undo Save as entity: sources containing the name are processed again without it.")
            undo.triggered.connect(lambda _=False, r=declared["rule_id"]: self._forget(r))
            actions.append(undo)
        elif not result.get("entities") and not result.get("problem"):
            save = with_icon(menu.addAction("Save as entity…"), "add")
            save.setToolTip("Name and type this selection; Papyrus finds it in every source.")
            save.triggered.connect(self._open_save_dialog)
            actions.append(save)
        actions.append(self._focus_action(menu, result))
        actions.extend(self._alias_actions(menu, result))
        if before is not None:
            for action in actions:
                menu.removeAction(action)
                menu.insertAction(before, action)

    def _focus_action(self, menu: QMenu, result):
        """Focus toggle: an entity focus when the selection is an entity, else a concept focus."""
        entity = (result.get("entities") or [None])[0]
        focused = bool(entity.get("focus_rule_id")) if entity else bool(result.get("concept_focus"))
        what = f"“{entity['name']}”" if entity else f"concept “{result.get('name', '')}”"
        action = with_icon(menu.addAction(("Remove research focus " if focused else "Mark as research focus: ") + what),
                           "focus_off" if focused else "focus")
        action.setToolTip("Research focuses sort first in People & Places and fill the Reading list. "
                          "The entity's type is never changed.")
        action.triggered.connect(self.focus_current)
        action.setEnabled(bool(getattr(self.ctx, "research_focus_service", None)))
        return action

    def _alias_actions(self, menu: QMenu, result):
        """Edit the selected entity's aliases, or add the selected words as an alias of a starred entity."""
        if not self._aliases.available:
            return []
        entity = (result.get("entities") or [None])[0]
        if entity:
            action = with_icon(menu.addAction(f"Aliases of “{entity['name']}”…"), "edit")
            action.setToolTip("Other wordings that mean this entity; each one found becomes its mention.")
            action.triggered.connect(lambda _=False, e=entity: self._aliases.edit(e["artifact_id"]))
            return [action]
        targets, name = result.get("focus_entities") or [], result.get("name") or ""
        if not targets or not name or result.get("problem"):
            return []
        sub = with_icon(menu.addMenu(f"Add “{name}” as an alias of"), "link")
        sub.setToolTip("Your research focuses (★). Every place these words are written becomes a mention of it.")
        for target in targets:
            item = with_icon(sub.addAction(f"{target['name']}"), "focus")
            item.triggered.connect(lambda _=False, t=target, n=name: self._aliases.add(t["artifact_id"], n))
        return [sub.menuAction()]

    # --------------------------------------------------------------- actions

    def focus_current(self) -> None:
        """Toggle the selection as a research focus (entity if it is one, else a concept)."""
        self.lookup()
        result = self._result
        if result is None:
            self._report(CHECKING)
            return
        entity = (result.get("entities") or [None])[0]
        if entity:
            self._focus.start("set_entity_focus", artifact_id=entity["artifact_id"],
                              focused=not entity.get("focus_rule_id"))
        elif result.get("concept_focus"):
            self._focus.start("clear_focus", rule_id=result["concept_focus"])
        elif result.get("name"):
            self._focus.start("set_concept_focus", text=result["name"])

    def _focus_saved(self, operation: str) -> None:
        result, self._focus.result = self._focus.result or {}, None
        label = result.get("label") or ""
        if operation == "clear_focus" or result.get("focused") is False:
            self._confirm(f"Removed the research focus{(' “' + label + '”') if label else ''}.")
        elif result.get("declared"):
            sources = _count(int(result.get("sources") or 0), "source")
            self._confirm(f"“{label}” is now a research focus and a Concept entity: finding it in {sources}.")
        else:
            problem = result.get("declare_problem")
            self._confirm(f"“{label}” is now a research focus." + (f" ({problem})" if problem else ""),
                          "warning" if problem else "success")
        self._text, self._result = "", None


    def todo_request(self):
        """The selection as a passage to follow up (None when nothing is selected)."""
        from gui.components.todo_requests import passage_request
        text = self._text_fn() or ""
        if not text.strip():
            return None
        return passage_request(text, path=self._path_fn() or "", page=self._page_fn())

    def todo_current(self) -> None:
        from gui.components.todo_add import add_to_todo
        request = self.todo_request()
        if request is None:
            self._report("Select some text first.")
        elif not add_to_todo(self.ctx, request, parent=self.owner):
            self._report("Open a project to keep a To-do list.")

    def _entity_todo(self, entity) -> None:
        from gui.components.todo_add import add_to_todo
        from gui.components.todo_requests import entity_request
        add_to_todo(self.ctx, entity_request(entity), parent=self.owner)

    def open_current(self) -> None:
        self.lookup()
        entities = (self._result or {}).get("entities") or []
        if entities:
            self._reveal(entities[0])
        else:
            self._report("The selection is not a saved entity yet." if self._result else CHECKING)

    def save_current(self) -> None:
        self.lookup()
        if self._result is None:
            self._report(CHECKING)
        elif (self._result.get("entities") or []):
            self._report("The selection is already an entity; use Open selected entity in Intelligence.")
        else:
            self._open_save_dialog()

    def _open_save_dialog(self) -> None:
        result = self._result or {}
        manager = getattr(self.ctx, "dialog_manager", None)
        if manager is None or not result.get("types"):
            self._report("Saving entities needs an open project.")
            return
        path = self._path_fn() or ""
        save = lambda name, kind: self._writes.start("declare_entity", name=name, entity_type=kind, path=path)
        manager.show(SaveEntityDialog, key="save_selection_entity", singleton=True,
                     factory=lambda: SaveEntityDialog(result.get("name") or "", result["types"], save, self.owner.window()))

    def _forget(self, rule_id: str) -> None:
        self._writes.start("forget_entity", rule_id=rule_id)

    def _reveal(self, entity) -> None:
        manager = getattr(self.ctx, "dock_manager", None)
        dock = manager.spawn("intelligence") if manager is not None else None
        widget = dock.widget() if dock is not None else None
        if widget is not None and hasattr(widget, "reveal_entity"):
            widget.reveal_entity(entity["artifact_id"], entity["name"])
        else:
            self._report("The Intelligence dock is not available.")

    def _written(self, operation: str) -> None:
        result, self._writes.result = self._writes.result or {}, None
        sources = _count(int(result.get("sources") or 0), "source")
        if operation == "declare_entity":
            where = f"found in {sources}; processing them now" if result.get("sources") else \
                "not found in processed text yet; it is applied when sources are processed"
            self._confirm(f"Saved “{result.get('name')}” as {result.get('type_label')}: {where}.")
        else:
            self._confirm(f"Removed the saved name “{result.get('name')}”; reprocessing {sources}.")
        self._text, self._result = "", None      # the next hover or menu asks again

    def _confirm(self, message: str, level: str = "success") -> None:
        """Saved changes that start reprocessing: a toast, so the user knows work is pending."""
        service = getattr(self.ctx, "notification_service", None)
        if service is None or not service.notify(message, level):
            self._report(message)

    def _report(self, message: str) -> None:
        bus = getattr(self.ctx, "bus", None)
        signal = getattr(bus, "status_message_requested", None)
        if signal is not None:
            signal.emit(message, STATUS_MS)

    def shutdown(self, *_):
        self._open_menu = None
        self._lookups.shutdown()
        self._writes.shutdown()
        self._focus.shutdown()
        self._aliases.shutdown()
