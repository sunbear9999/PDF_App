import os
import shiboken6
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QFrame, QComboBox,
                             QMenu, QTabWidget)
from PySide6.QtCore import Qt, QTimer

from gui.components.dialogs.tag_manager_dialog import TagAssignmentDialog
from gui.managers.dialog_manager import exec_as_modal, get_for_widget
from gui.components.flow_layout import FlowLayout
from core.events.event_bus import EventBus
from core.events.domains.document_events import DocumentEvent, DocumentEventPayload, DocumentIntent, DocumentPayload
from core.events.domains.metadata_events import NotesEvent, NotesEventPayload, NotesIntent, NotesPayload
from gui.icons import icon, with_icon

NOTE_PREVIEW_CHARS = 3000


class NoteBubble(QFrame):
    def __init__(self, tab, data_dict):
        super().__init__(tab if isinstance(tab, QWidget) else None)
        self.tab = tab
        self.row = data_dict
        self.pdf_path = data_dict["pdf_path"]
        self.page_num = data_dict["page_num"]
        self.annot_id = data_dict["annot_id"]
        self.is_ai = data_dict["is_ai"]
        self.source_type = data_dict.get("source_type", "pdf")
        self._legacy_selection = data_dict.get('legacy_selection')
        self._legacy_body = data_dict.get('content') or ''
        self.linked_actions = None
        if data_dict.get("project_note"):
            from gui.components.linked_note_actions import LinkedNoteActions
            self.linked_actions = LinkedNoteActions(getattr(tab, "_ctx", None), data_dict, self)
        color = data_dict["color"]

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)

        header_layout = QHBoxLayout()
        doc_name = os.path.basename(self.pdf_path)
        if self.source_type in ("video", "audio"):
            self.lbl_page = with_icon(QLabel(f"{doc_name} - {self._fmt_time(self.page_num)}"),
                                      "video" if self.source_type == "video" else "audio")
        elif self.source_type == 'pdf':
            self.lbl_page = with_icon(QLabel(f"{doc_name} - Pg {self.page_num + 1}"), "document")
        else:
            self.lbl_page = with_icon(QLabel(f"{doc_name} — recorded source selection"), "document")
        header_layout.addWidget(self.lbl_page)

        # Render Tag Dots from passed data
        for t in data_dict.get("tags", []):
            tag_name = t.get("name", "")
            tag_color = t.get("color", "#808080")
            btn_tag = QPushButton()
            btn_tag.setFixedSize(12, 12)
            btn_tag.setStyleSheet(f"background-color: {tag_color}; border-radius: 6px; border: none;")
            btn_tag.setToolTip(f"Filter by tag: {tag_name}")
            btn_tag.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_tag.clicked.connect(lambda checked, name=tag_name: self.tab.apply_tag_filter(name))
            header_layout.addWidget(btn_tag)

        if self.is_ai:
            self.lbl_ai = with_icon(QLabel("AI Note"), "ai")
            header_layout.addWidget(self.lbl_ai)

        header_layout.addStretch()

        colors = [("Yellow", (1.0, 0.9, 0.0)), ("Green", (0.0, 0.8, 0.4)), ("Blue", (0.2, 0.6, 1.0)), ("Purple", (0.7, 0.4, 1.0)), ("Red", (1.0, 0.3, 0.3))]
        def is_close(c1, c2):
            if not c1 or not c2 or len(c1) != len(c2): return False
            return all(abs(c1[i] - c2[i]) < 0.05 for i in range(len(c1)))

        for c_name, c_val in colors:
            btn_c = QPushButton()
            btn_c.setFixedSize(16, 16)
            color_val = color
            if isinstance(color_val, str) and color_val.startswith("#"):
                color_val = tuple(int(color_val[i:i + 2], 16) / 255 for i in (1, 3, 5))
            border = "2px solid white" if is_close(c_val, color_val) else "none"
            btn_c.setStyleSheet(f"background-color: rgb({int(c_val[0]*255)}, {int(c_val[1]*255)}, {int(c_val[2]*255)}); border-radius: 8px; border: {border};")
            btn_c.setToolTip(f"Change to {c_name}")
            btn_c.setAccessibleName(f"Change project note color to {c_name}")
            btn_c.clicked.connect(lambda checked, c=c_val: self.linked_actions.set_color(c) if self.linked_actions else self.tab.bus.notes_action_requested.emit(
                NotesIntent.CHANGE_COLOR,
                NotesPayload(pdf_path=self.pdf_path, page_num=self.page_num, annot_id=self.annot_id, color=c),
            ))
            if not self.linked_actions:
                btn_c.setEnabled(False)
                btn_c.setToolTip('Adopt or reselect this legacy observation to edit a project copy.')
            header_layout.addWidget(btn_c)

        header_layout.addSpacing(10)

        self.btn_del = with_icon(QPushButton(""), "close")
        self.btn_del.setFixedSize(24, 24)
        self.btn_del.setAccessibleName("Delete project note")
        self.btn_del.clicked.connect(lambda: self.linked_actions.delete() if self.linked_actions else self.tab.bus.notes_action_requested.emit(
            NotesIntent.DELETE,
            NotesPayload(pdf_path=self.pdf_path, page_num=self.page_num, annot_id=self.annot_id),
        ))
        if not self.linked_actions:
            self.btn_del.setEnabled(False)
            self.btn_del.setToolTip('The physical original is read only. Adopt or reselect to manage a project copy.')
        header_layout.addWidget(self.btn_del)
        layout.addLayout(header_layout)

        self.lbl_subj = QLabel(f'"{data_dict["subject"][:NOTE_PREVIEW_CHARS]}"')
        self.lbl_subj.setToolTip('Source quotation preview. Inspect the recorded reference to read the complete passage.')
        self.lbl_subj.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_subj.setWordWrap(True)
        self.lbl_subj.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        layout.addWidget(self.lbl_subj)

        if data_dict["content"]:
            self.lbl_content = QLabel(data_dict['content'][:NOTE_PREVIEW_CHARS])
            self.lbl_content.setToolTip('Commentary preview. Edit/Inspect opens the complete saved note.')
            self.lbl_content.setTextFormat(Qt.TextFormat.PlainText)
            self.lbl_content.setWordWrap(True)
            self.lbl_content.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            layout.addWidget(self.lbl_content)

        ctx = getattr(self.tab, '_ctx', None)
        if self.linked_actions:
            layout.addWidget(self.linked_actions.edit_button)
            layout.addWidget(self.linked_actions.status)
        if self._legacy_selection:
            from gui.components.artifact_actions import bind_artifact_action
            label = QLabel('Physical annotation · original authorship unrecorded', self)
            label.setWordWrap(True)
            layout.addWidget(label)
            adopt = QPushButton('Adopt as project note…', self)
            adopt.setToolTip('Preview a guarded copy. The physical annotation is retained; existing project notes are not overwritten.')
            adopt.clicked.connect(self.adopt_legacy)
            layout.addWidget(adopt)
            bind_artifact_action(ctx, self, 'intelligence.note.adopt', 'Adopt Physical Annotation',
                                 self.adopt_legacy, mount='toolbar:notes')
        self.reference_widget = None
        if ctx is not None:
            from gui.components.artifact_reference import ArtifactReferenceWidget
            self.reference_widget = ArtifactReferenceWidget(ctx, data_dict.get("artifact_ref") or {}, self)
            layout.addWidget(self.reference_widget)
        tm = getattr(ctx, 'theme_manager', None) if ctx else None
        if tm:
            self.apply_theme(tm.get_theme())

    def adopt_legacy(self):
        if self._legacy_selection:
            from gui.components.dialogs.reference_note_dialog import open_selection_note
            open_selection_note(getattr(self.tab, '_ctx', None), self._legacy_selection,
                                self._legacy_body, parent=self)

    def apply_theme(self, theme):
        pass

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self.reference_widget is not None and self.reference_widget.reference.artifact_id:
                self.reference_widget.jump()
                super().mousePressEvent(event)
                return
            if self.source_type in ("video", "audio"):
                ctx = getattr(self.tab, "_ctx", None)
                viewer = getattr(ctx, "viewer", None) if ctx else None
                source = None
                pm = getattr(ctx, "project_manager", None) if ctx else None
                if pm and hasattr(pm, "get_source_entity_by_path"):
                    source = pm.get_source_entity_by_path(self.pdf_path)
                if viewer and hasattr(viewer, "jump_to_video"):
                    viewer.jump_to_video(source_id=source.id if source else None, path=self.pdf_path, timestamp=self.page_num or 0)
            else:
                self.tab.bus.document_action_requested.emit(DocumentIntent.JUMP_TO_LOCATION, DocumentPayload(
                    path=self.pdf_path, page_num=self.page_num, annot_id=self.annot_id))
        super().mousePressEvent(event)

    def _fmt_time(self, seconds):
        seconds = int(seconds or 0)
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def contextMenuEvent(self, event):
        self.open_menu(event.globalPos())

    def open_menu(self, place):
        menu = QMenu(self)
        ctx = getattr(self.tab, '_ctx', None)
        tm = getattr(ctx, 'theme_manager', None) if ctx else None
        if tm:
            theme = tm.get_theme()
            menu.setStyleSheet(f"QMenu {{ background-color: {theme['bg_panel']}; color: {theme['text_main']}; border: 1px solid {theme['border']}; padding: 5px; font-weight: bold; }} QMenu::item:selected {{ background-color: {theme['accent']}; color: #ffffff; }}")

        from gui.components.note_to_workspace import add_menu_item
        add_menu_item(menu, ctx, [self.row], self.tab.collection.status.setText)
        tag_action = with_icon(menu.addAction("Manage Tags"), "tag")
        tag_action.triggered.connect(self.manage_tags)
        from gui.components.todo_add_points import add_note_action
        add_note_action(menu, ctx, self)
        # Inject DockActionSpec actions for the notes annotation mount
        try:
            from core.engine.dock_mounts import NOTES_CONTEXT_MENU_ANNOTATION
            from gui.components.dock_action_mixin import inject_dock_actions_into_menu
            inject_dock_actions_into_menu(
                menu, NOTES_CONTEXT_MENU_ANNOTATION, dock_id="notes_dock", zone="context_menu:annotation",
                app_context=ctx, source_path=self.pdf_path, extra={"annot_id": self.annot_id, "page_num": self.page_num})
        except Exception:
            pass
        menu.exec(place)

    def manage_tags(self):
        dlg = TagAssignmentDialog(self.annot_id, "node", self)
        annot_id = self.annot_id

        def _on_accepted():
            self.tab.bus.notes_action_requested.emit(
                NotesIntent.SYNC_TAGS, NotesPayload(annot_id=annot_id)
            )

        dlg.accepted.connect(_on_accepted)
        dm = get_for_widget(self)
        if dm:
            dm.show_instance(dlg)
        else:
            if exec_as_modal(dlg):
                _on_accepted()


class NotesTab(QWidget):
    def __init__(self, app_context=None, parent=None):
        super().__init__(parent)
        self._ctx = app_context
        self.bus = EventBus.get_instance()
        self._is_destroyed = False
        self._notes_dirty = True

        self._build_ui()

        # Listen to Event Bus for Annotations
        self.bus.notes_data_ready.connect(self._handle_notes_event)
        self.bus.highlight_created.connect(self._handle_document_event)
        self.bus.highlight_updated.connect(self._handle_document_event)
        self.bus.highlight_deleted.connect(self._handle_document_event)
        self.bus.pdf_switched.connect(self._handle_document_event)
        self.bus.source_switched.connect(self._source_changed)
        self.bus.intelligence_state_changed.connect(self._handle_intelligence_event)
        self.destroyed.connect(self._on_destroyed)
        QTimer.singleShot(0, self, self._safe_refresh_notes)

    def _safe_refresh_notes(self):
        try:
            self.refresh_notes()
        except Exception as e:
            import traceback
            print(f"[NotesTab] refresh_notes error: {e}")
            traceback.print_exc()

    def _on_destroyed(self, *_args):
        self._is_destroyed = True
        for signal, slot in (
            (self.bus.notes_data_ready, self._handle_notes_event),
            (self.bus.highlight_created, self._handle_document_event),
            (self.bus.highlight_updated, self._handle_document_event),
            (self.bus.highlight_deleted, self._handle_document_event),
            (self.bus.pdf_switched, self._handle_document_event),
            (self.bus.source_switched, self._source_changed),
            (self.bus.intelligence_state_changed, self._handle_intelligence_event),
        ):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    def _handle_notes_event(self, event: NotesEvent, payload: NotesEventPayload):
        if event == NotesEvent.DATA_READY:
            self.refresh_notes()

    def _source_changed(self, *_):
        self.refresh_notes()

    def _handle_intelligence_event(self, event, payload):
        from core.events.domains.intelligence_events import IntelligenceEvent
        if event in {IntelligenceEvent.LINKED_NOTE_CHANGED, IntelligenceEvent.ARTIFACT_REVIEWED}:
            self._safe_refresh_notes()

    def _handle_document_event(self, event: DocumentEvent, payload: DocumentEventPayload):
        if event in {
            DocumentEvent.HIGHLIGHT_CREATED,
            DocumentEvent.HIGHLIGHT_UPDATED,
            DocumentEvent.HIGHLIGHT_DELETED,
            DocumentEvent.PDF_SWITCHED,
        }:
            self.refresh_notes()

    def _build_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        self.tab_widget = QTabWidget()

        # 1. Annotations Tab (original UI)
        self.annotations_widget = QWidget()
        annot_layout = QVBoxLayout(self.annotations_widget)
        annot_layout.setContentsMargins(5, 5, 5, 5)

        ctrl_layout = FlowLayout(spacing=6)                # wraps when the dock is narrow
        self.lbl = QLabel("Notes")
        ctrl_layout.addWidget(self.lbl)

        self.scope_combo = QComboBox()
        self.scope_combo.addItems(["Current Document", "Entire Project"])
        self.scope_combo.currentIndexChanged.connect(self.refresh_notes)
        ctrl_layout.addWidget(self.scope_combo)

        self.tag_combo = QComboBox()
        self.tag_combo.setEditable(True)
        self.tag_combo.setToolTip("Choose a suggested tag or type an exact tag name.")
        self.tag_combo.addItem("All Tags", None)
        self.tag_combo.currentIndexChanged.connect(self.refresh_notes)
        self.tag_combo.textActivated.connect(self.refresh_notes)
        self.tag_combo.lineEdit().editingFinished.connect(self.refresh_notes)
        self.tag_combo.setAccessibleName('Filter notes by tag; type an exact tag name and press Enter')
        ctrl_layout.addWidget(self.tag_combo)
        refresh = QPushButton('Refresh notes', self)
        refresh.clicked.connect(self.refresh_notes)
        ctrl_layout.addWidget(refresh)
        from gui.components.artifact_actions import bind_artifact_action
        bind_artifact_action(self._ctx, self, 'intelligence.notes.refresh', 'Refresh Notes', self.refresh_notes, 'toolbar:notes')
        annot_layout.addLayout(ctrl_layout)

        from gui.components.paged_collection import PagedCollection
        from gui.components.artifact_tasks import ArtifactTaskRunner
        self.collection = PagedCollection(self._ctx, self)
        self.collection.pager.register_actions('intelligence.notes', 'toolbar:notes')
        self.collection.pager.requested.connect(self._load_page)
        self.collection.selected.connect(self._select_note)
        self.collection.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.collection.view.customContextMenuRequested.connect(self._list_menu)
        annot_layout.addWidget(self.collection, 1)
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_content = QWidget(self.scroll_area)
        self.scroll_layout = QVBoxLayout(self.scroll_content)
        self.scroll_area.setWidget(self.scroll_content)
        self.collection.set_detail(self.scroll_area, persistent=True)
        self.collection.splitter.setStretchFactor(0, 1)
        self.collection.splitter.setStretchFactor(1, 1)
        self.collection.splitter.setSizes([350, 300])
        self.runner = ArtifactTaskRunner(self._ctx, self, service_name='reference_note_service')
        self.runner.completed.connect(self._notes_page)
        self.runner.failed.connect(self._notes_failed)
        self.destroyed.connect(self.runner.shutdown)
        if getattr(self._ctx, 'bus', None):
            self._ctx.bus.project_clearing_started.connect(self._clear_notes)

        self.tab_widget.addTab(self.annotations_widget, icon("note", self.tab_widget), "Notes")
        # Entities, citations and mentions live in the Intelligence dock (the old Discovery tab is gone).

        self.tab_widget.currentChanged.connect(self._on_tab_changed)
        main_layout.addWidget(self.tab_widget)

    def _on_tab_changed(self, index):
        if index == 0 and self._notes_dirty:
            self.refresh_notes()

    def apply_tag_filter(self, tag_name):
        self.tab_widget.setCurrentIndex(0)
        index = self.tag_combo.findData(tag_name)
        if index >= 0:
            self.tag_combo.setCurrentIndex(index)
        else:
            self.tag_combo.setEditText(tag_name or 'All Tags')
        self.refresh_notes()

    def refresh_tag_list(self):
        """Compatibility callers use the same bounded, asynchronous snapshot."""
        self.refresh_notes()

    def refresh_notes(self):
        if not self._can_use_notes_layout():
            return
        if not self.isVisible() or not self.annotations_widget.isVisible():
            self._notes_dirty = True
            return
        self._notes_dirty = False
        if getattr(self._ctx, 'reference_note_service', None) is None:
            self._clear_notes()
            return
        self.collection.pager.reset()

    def showEvent(self, event):
        super().showEvent(event)
        if self._notes_dirty:
            QTimer.singleShot(0, self, self._safe_refresh_notes)

    def _load_page(self):
        viewer = getattr(self._ctx, 'viewer', None)
        path = getattr(viewer, 'current_source_path', None) or getattr(viewer, 'pdf_path', None)
        if self.scope_combo.currentIndex() == 0 and not path:
            self.collection.apply({'items': []})
            return
        self.collection.status.setText('Loading notes…')
        self.collection.setEnabled(False)
        self.runner.start('query_notes', source_path=path if self.scope_combo.currentIndex() == 0 else '',
                          tag=self.tag_combo.currentData() or (self.tag_combo.currentText() if self.tag_combo.currentText() != 'All Tags' else ''), cursor=self.collection.pager.cursor)

    def _notes_page(self, operation):
        if operation != 'query_notes':
            return
        snapshot, self.runner.result = self.runner.result or {}, None
        self.collection.setEnabled(True)
        selected_tag = self.tag_combo.currentText()
        self.tag_combo.blockSignals(True)
        self.tag_combo.clear()
        self.tag_combo.addItem('All Tags', None)
        for tag in snapshot.get('tags') or []:
            self.tag_combo.addItem(tag['name'], tag['name'])
        self.tag_combo.setCurrentText(selected_tag)
        self.tag_combo.blockSignals(False)
        self.collection.apply(snapshot)

    def _notes_failed(self, message):
        self.collection.setEnabled(True)
        self.collection.status.setText(message + ' Change scope or refresh to restart.')

    def _clear_notes(self, *_):
        if hasattr(self, 'runner'):
            self.runner.cancel()
        if hasattr(self, 'collection'):
            self.collection.apply({'items': []})
        self._render_notes([])

    def _list_menu(self, position):
        """Right-click on a note in the list: show its card below now, and open that card's menu."""
        index = self.collection.view.indexAt(position)
        if index.isValid():
            self.collection.view.setCurrentIndex(index)
            self.collection.publish_now()          # not while the menu is open: it would replace the card
            self.scroll_layout.itemAt(0).widget().open_menu(self.collection.view.viewport().mapToGlobal(position))

    def _select_note(self, index):
        self._render_notes([self.collection.model.items[index]] if index >= 0 else [])

    def _render_notes(self, notes_data_list):
        if not self._can_use_notes_layout():
            return

        while self.scroll_layout.count():
            item = self.scroll_layout.takeAt(0)
            widget = item.widget()
            if widget and shiboken6.isValid(widget):
                widget.deleteLater()

        for data in notes_data_list:
            bubble = NoteBubble(self, data)
            self.scroll_layout.addWidget(bubble)
        if not notes_data_list:
            empty = QLabel("No notes found for this scope.")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("margin-top: 20px;")
            empty.setProperty("muted", True)
            self.scroll_layout.addWidget(empty)

    def update_theme(self, theme):
        if self._is_destroyed or not shiboken6.isValid(self):
            return
        self.setStyleSheet(f"background-color: {theme['bg_main']};")

        self.scroll_area.setStyleSheet("background: transparent; border: none;")
        self.scroll_area.viewport().setStyleSheet(f"background-color: {theme['bg_main']};")
        self.scroll_content.setStyleSheet(f"background-color: {theme['bg_main']};")
        self.lbl.setStyleSheet(f"font-size: 16px; font-weight: bold; padding-left: 5px; color: {theme['text_main']};")
        self.scope_combo.setStyleSheet(f"background-color: {theme['bg_input']}; color: {theme['text_main']}; border: 1px solid {theme['border']};")
        self.tag_combo.setStyleSheet(f"background-color: {theme['bg_input']}; color: {theme['text_main']}; border: 1px solid {theme['border']};")

        if self._can_use_notes_layout():
            for i in range(self.scroll_layout.count()):
                widget = self.scroll_layout.itemAt(i).widget()
                if isinstance(widget, NoteBubble):
                    widget.apply_theme(theme)


        self.tab_widget.setStyleSheet(f"""
            QTabWidget::pane {{ border-top: 1px solid {theme['border']}; }}
            QTabBar::tab {{ background: {theme['bg_panel']}; color: {theme['text_main']}; padding: 6px 12px; border: 1px solid transparent; border-top-left-radius: 4px; border-top-right-radius: 4px; }}
            QTabBar::tab:selected {{ background: {theme['bg_main']}; font-weight: bold; border: 1px solid {theme['border']}; border-bottom-color: {theme['bg_main']}; }}
        """)

    def _can_use_notes_layout(self):
        try:
            return (
                not self._is_destroyed
                and shiboken6.isValid(self)
                and hasattr(self, "scroll_layout")
                and shiboken6.isValid(self.scroll_layout)
                and hasattr(self, "scroll_content")
                and shiboken6.isValid(self.scroll_content)
            )
        except RuntimeError:
            return False
