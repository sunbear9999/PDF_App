"""Modeless paged Inbox with off-thread reads and explicit independent canvas copies.

The header says how many records are not on this board yet (exactly, or "≥ N" while PDF
annotations are unread). "Add all remaining" imports page after page, 25 at a time, until
nothing new is left, and can be stopped. Records already on the board are never added twice.
"""
import weakref
from PySide6.QtCore import Qt, QPointF
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QComboBox, QPushButton, QTextEdit, QLabel,
                               QAbstractItemView)
from core.events.domains.workspace_events import WorkspaceIntent, WorkspacePayload
from gui.components.paged_collection import PagedCollection
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.components.artifact_actions import bind_artifact_action

PAGE_LIMIT = 25
ROW_SPACING = 120


def open_workspace_inbox(ctx, view):
    manager = getattr(ctx, 'dialog_manager', None)
    if manager is None: return None
    return manager.show(WorkspaceInboxDialog, key=f'workspace_inbox:{id(view)}', singleton=True,
        factory=lambda: WorkspaceInboxDialog(ctx, view).configure(view))


def board_identities(view):
    return {key for node in view.nodes.values() for key in (node.node_id, getattr(node, 'highlight_id', None)) if key}


def count_text(counted):
    remaining = counted.get('remaining')
    if remaining is None:
        return ''
    total = f"{remaining}" if counted.get('exact') else f"≥ {remaining}"
    noun = 'note' if remaining == 1 and counted.get('exact') else 'notes'
    text = f"{total} {noun} not on this board · {counted.get('already_added', 0)} already added"
    if not counted.get('exact'):
        text += " (annotations inside PDF files are counted as pages are read)"
    return text


class WorkspaceInboxDialog(QDialog):
    def __init__(self, app_context, parent=None):
        super().__init__(parent)
        self.ctx, self.view, self.snapshot = app_context, None, {}
        self._add_all, self._attempted, self._added = False, set(), 0
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle('Workspace Inbox — independent copies'); self.resize(780, 720)
        layout = QVBoxLayout(self)
        self.kind = QComboBox(self)
        for label, key in (('Project notes & read-only source observations', 'notes'), ('Canonical intelligence entities (search, sort, filter)…', 'entities'),
                           ('Saved discovery entities (legacy)', 'discoveries'), ('Stored legacy note snapshots (including DB-only notes)', 'legacy_notes')):
            self.kind.addItem(label, key)
        self.kind.setAccessibleName('Inbox collection')
        layout.addWidget(self.kind)
        self.count_label = QLabel('', self)
        self.count_label.setWordWrap(True)
        self.count_label.setAccessibleName('Records not on this board yet')
        layout.addWidget(self.count_label)
        self.collection = PagedCollection(app_context, self)
        self.collection.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.collection.pager.register_actions('intelligence.inbox', 'toolbar:workspace:inbox')
        self.detail = QTextEdit(self); self.detail.setReadOnly(True)
        self.detail.setAccessibleName('Selected Inbox quotation and commentary')
        self.collection.set_detail(self.detail, persistent=True)
        self.collection.selected.connect(self._selected)
        layout.addWidget(self.collection, 1)
        row = QHBoxLayout()
        self.select_button = QPushButton('Select all on this page', self)
        self.add_button = QPushButton('Add selected', self)
        self.add_all_button = QPushButton('Add all remaining', self)
        self.refresh_button = QPushButton('Refresh', self)
        for button, method, key, label in ((self.select_button, self.select_page, 'select_page', 'Select Whole Inbox Page'),
                                           (self.add_button, self.add_selected, 'add', 'Add Inbox Selection'),
                                           (self.add_all_button, self.toggle_add_all, 'add_all', 'Add All Remaining Inbox Records'),
                                           (self.refresh_button, self.refresh, 'refresh', 'Refresh Workspace Inbox')):
            button.clicked.connect(method); row.addWidget(button)
            bind_artifact_action(app_context, self, 'intelligence.inbox.' + key, label, method, 'toolbar:workspace:inbox')
        layout.addLayout(row)
        self.reader = ArtifactTaskRunner(app_context, self, service_name='reference_note_service')
        self.reader.completed.connect(self._ready); self.reader.failed.connect(self._failed)
        self.reader.busy_changed.connect(self._busy)
        self.destroyed.connect(self.reader.shutdown)
        self.kind.currentIndexChanged.connect(self.refresh)
        self.collection.pager.requested.connect(self.read)
        bus = getattr(app_context, 'bus', None)
        if bus is not None: bus.project_clearing_started.connect(self.close)
        self._help()

    def configure(self, view):
        self.view = weakref.ref(view); self.workspace_id = view.current_workspace_id
        self.refresh(); return self

    def _view(self):
        view = self.view() if self.view else None
        return view if view is not None and view.current_workspace_id == self.workspace_id else None

    def _busy(self, busy):
        has_items = bool(self.snapshot.get('items'))
        self.add_button.setEnabled(not busy and has_items and not self._add_all)
        self.select_button.setEnabled(has_items)

    def refresh(self, *_):
        if self.view is None: return
        if self.kind.currentData() == 'entities':
            # Entities have their own searchable, sorted picker; the Inbox keeps notes.
            from gui.components.dialogs.workspace_entity_picker import open_entity_picker
            self.kind.blockSignals(True); self.kind.setCurrentIndex(0); self.kind.blockSignals(False)
            open_entity_picker(self.ctx, self.parentWidget() or self)
        self.collection.pager.cursor, self.collection.pager.next_cursor, self.collection.pager.history = '', '', []
        self.read()

    def read(self):
        view = self._view()
        if view is None:
            self._failed('The workspace changed. Reopen its Inbox.'); return
        self.snapshot = {}; self.add_button.setEnabled(False)
        self.excluded = tuple(sorted(board_identities(view)))
        self.collection.status.setText('Reading one page; source files are only read by a background worker.')
        self.reader.start('query_workspace_inbox', kind=self.kind.currentData(), excluded_ids=self.excluded,
            cursor=self.collection.pager.cursor, limit=PAGE_LIMIT)

    def _ready(self, operation):
        result, self.reader.result = self.reader.result or {}, None
        if operation == 'prepare_workspace_import':
            self._import(result); return
        if operation == 'count_workspace_inbox':
            self.count_label.setText(count_text(result)); return
        if not result.get('items') and result.get('next_cursor') and not result.get('exhausted'):
            # The time budget ran out before anything turned up: keep reading, don't show an empty page.
            self.collection.pager.cursor = result['next_cursor']
            self.read(); return
        self.snapshot = result; self.collection.apply(result)
        self._busy(False)
        if self._add_all and self._continue_add_all(result):
            return
        if self.kind.currentData() in {'notes', 'legacy_notes'}:
            self.reader.start('count_workspace_inbox', kind=self.kind.currentData(), excluded_ids=self.excluded)
        else:
            self.count_label.setText('')

    def _selected(self, index):
        items = self.collection.model.items
        if not 0 <= index < len(items): self.detail.clear(); return
        item = items[index]
        self.detail.setPlainText('\n\n'.join(str(value) for value in (
            item.get('title'), item.get('pdf_path'), item.get('subject'), item.get('content'), item.get('preview')) if value))

    def select_page(self):
        self.collection.view.selectAll()

    def add_selected(self):
        if not self.snapshot or self.reader.busy: return
        indices = self.collection.view.selectionModel().selectedRows()
        self._prepare([self.collection.model.items[index.row()] for index in indices])

    def _prepare(self, items):
        if items:
            self.reader.start('prepare_workspace_import', items=items, expected_project=self.snapshot['project_identity'],
                expected_revision=self.snapshot['selection_revision'])

    def toggle_add_all(self):
        if self._add_all:
            self._stop_add_all('Stopped. {added} added.')
            return
        self._add_all, self._attempted, self._added = True, set(), 0
        self.add_all_button.setText('Stop adding')
        self.refresh()

    def _continue_add_all(self, result):
        """Import this page; stop when the page is empty or holds nothing new (no endless loop)."""
        fresh = [item for item in result.get('items') or [] if item['inbox_id'] not in self._attempted]
        if not fresh and result.get('next_cursor') and not result.get('exhausted'):
            self.collection.pager.cursor = result['next_cursor']   # nothing new here; read on
            self.read()
            return True
        if not fresh:
            self._stop_add_all('Done. {added} added.')
            return False
        self._attempted.update(item['inbox_id'] for item in fresh)
        self.collection.status.setText(f'Adding… {self._added} added so far.')
        self._prepare(fresh)
        return True

    def _stop_add_all(self, message):
        self._add_all = False
        self.add_all_button.setText('Add all remaining')
        self.collection.status.setText(message.format(added=self._added))

    def _import(self, result):
        view = self._view()
        db = getattr(self.ctx.project_manager, 'db_intelligence', None)
        if view is None or tuple(result['project_identity']) != (id(db), id(getattr(db, '_conn', None))):
            self._failed('The project or workspace changed; no copies were added.'); return
        present = board_identities(view)
        items = [item for item in result['items'] if item['data'].get('id') not in present]
        if items:
            view.save_state_for_undo()
            center = view.mapToScene(view.viewport().rect().center())
            entities = []
            for index, item in enumerate(items):
                if item['kind'] == 'annotation':
                    view.add_node_from_annotation(item['data'], persist=True, position=center + QPointF(0, index * ROW_SPACING))
                else: entities.append(item['data'])
            if entities:
                self.ctx.bus.workspace_action_requested.emit(WorkspaceIntent.IMPORT_GRAPH,
                    WorkspacePayload(extra={'graph': {'entities': entities, 'relations': []}, 'registered_types': True}))
            view.update_scene_bounds()
        self._added += len(items)
        self.refresh()

    def _failed(self, error):
        if self._add_all:
            self._stop_add_all('Stopped after an error. {added} added.')
        self.collection.status.setText(str(error)); self.add_button.setEnabled(False)

    def _help(self):
        self.setWhatsThis('F1 explains bounded Inbox pages, read-only legacy observations and independent workspace copies. Adding copies never changes source notes or canonical entities.')
        registry = getattr(getattr(self.ctx, 'help_service', None), 'ui_target_registry', None)
        if registry:
            identity = 'intelligence.inbox.' + str(id(self))
            registry.register_widget(identity, self, 'core.intelligence.inbox')
            self.destroyed.connect(lambda *_, r=registry, key=identity: r.unregister(key))

    def closeEvent(self, event):
        self._add_all = False
        self.reader.shutdown(); self.collection.selection_timer.stop()
        super().closeEvent(event)
