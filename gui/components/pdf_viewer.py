# gui/components/pdf_viewer.py
import fitz
import webbrowser
from PySide6.QtWidgets import (QGraphicsView, QGraphicsScene, QGraphicsPixmapItem, QGraphicsRectItem,
                             QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QComboBox, QCheckBox, QApplication)
from PySide6.QtGui import QImage, QPixmap, QPainter, QColor, QBrush, QPen, QShortcut, QKeySequence
from PySide6.QtCore import Qt, QThread, Signal, QRectF, QTimer
from PySide6.QtCore import QPointF, QPoint
from PySide6.QtCore import QEvent

from gui.components.annotation_manager import AnnotationManager
from gui.components.reading_mode_widget import ReadingModeWidget
from gui.components.search_bar_widget import SearchBarWidget
from core.reading_mode import ReadingModeController
from core.events.event_bus import EventBus
from core.events.domains.document_events import DocumentEvent, DocumentEventPayload, DocumentIntent, DocumentPayload
from core.events.domains.project_events import ProjectEvent, ProjectEventPayload
from core.events.domains.data_dock_events import DataDockIntent
from core.models.data_dock_models import PdfRegion
from gui.theme.theme import ThemeManager
class PageHUD(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("""
            background-color: rgba(30, 30, 30, 200);
            border-radius: 8px;
            color: white;
            padding: 4px;
        """)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 8, 2)
        self.label_page = QLabel("Page:", self)
        self.line_edit = QLineEdit(self)
        self.line_edit.setFixedWidth(40)
        self.line_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.line_edit.setStyleSheet("""
            background: #222;
            color: white;
            border: 1px solid #444;
            border-radius: 4px;
            padding: 2px 4px;
        """)
        self.label_total = QLabel("/ 1", self)
        self.btn_jump = QPushButton("Jump", self)
        self.btn_jump.setStyleSheet("""
            background: #444;
            color: white;
            border-radius: 4px;
            padding: 2px 8px;
        """)
        layout.addWidget(self.label_page)
        layout.addWidget(self.line_edit)
        layout.addWidget(self.label_total)
        layout.addWidget(self.btn_jump)
        self.setLayout(layout)
        self._block_update = False

    def update_hud(self, current_page, total_pages):
        self._block_update = True
        self.line_edit.setText(str(current_page))
        self.label_total.setText(f"/ {total_pages}")
        self._block_update = False



from queue import Queue
from core.render_worker import RenderWorker, render_page_image
from gui.components.viewer_memory import register_viewer_pages

class PDFViewer(QGraphicsView):
    def viewportEvent(self, event):
            # Keep HUD in bottom left of viewport on scroll/resize
            result = super().viewportEvent(event)
            if hasattr(self, 'page_hud') and self.page_hud.isVisible():
                self.page_hud.move(20, self.viewport().height() - self.page_hud.height() - 20)
            return result
    annotation_clicked = Signal(str,int)

    def __init__(self, app_context=None, parent=None):
        super().__init__(parent)
        self._app_ctx = app_context
        self.bus = EventBus.get_instance()
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

        self.doc = None
        self.base_zoom = 1.5
        settings_service = getattr(app_context, "source_viewer_settings_service", None)
        settings = settings_service.get_settings() if settings_service else None
        self.dark_mode_enabled = getattr(settings, "dark_mode_enabled", False)
        self.theme_mode_enabled = getattr(settings, "theme_mode_enabled", False)
        self.page_placeholders = []  # QGraphicsRectItem for each page
        self.page_pixmaps = [None] * 0  # QGraphicsPixmapItem for each page, or None
        self.worker = None
        self.annot_manager = AnnotationManager(self, app_context)
        register_viewer_pages(self, app_context)
        from gui.components.project_highlight_layer import ProjectHighlightLayer
        self.project_highlights = ProjectHighlightLayer(app_context, self)
        from gui.components.note_hit_controller import NoteHitController
        self.note_hits = NoteHitController(app_context, self, self.project_highlights)
        from gui.components.document_link_layer import DocumentLinkLayer
        from gui.components.link_hover_controller import LinkHoverController
        self.document_links = DocumentLinkLayer(app_context, self)
        self.link_hover = LinkHoverController(app_context, self, self.document_links)
        from gui.components.reading_position import ReadingPositionReporter
        self.reading_position = ReadingPositionReporter(app_context, self)
        self._data_select_active = False
        self._data_select_start = None
        self._data_select_rect_item = None
        self._data_select_page = None
        self._data_select_page_item = None
        self._data_select_request_id = None
        self.bus.data_dock_action_requested.connect(self._handle_data_dock_intent)

        self.pending_jump = None

        self.search_bar = SearchBarWidget(self.viewport())
        self.search_bar.hide()
        self.search_hits = []           # flat list of individual quads (for highlighting)
        self.search_phrase_hits = []    # grouped list of {pdf, page, quads} (for navigation/count)
        self.current_hit_index = -1
        self.search_highlight_items = []
        self.pending_search_jump = None
        self.current_links = []
        self.page_links = {}

        self.current_search_text = ""
        self.current_search_scope = ""
        self.current_match_case = False

        self.search_debounce_timer = QTimer(self)
        self.search_debounce_timer.setSingleShot(True)
        self.search_debounce_timer.timeout.connect(self.trigger_search)

        self.search_bar.search_input.textChanged.connect(self._on_search_text_changed)
        self.search_bar.search_input.returnPressed.connect(self._on_search_return_pressed)
        self.search_bar.btn_next.clicked.connect(self.next_search_hit)
        self.search_bar.btn_prev.clicked.connect(self.prev_search_hit)
        self.search_bar.btn_close.clicked.connect(self.toggle_search_bar)
        self.search_bar.scope_combo.currentIndexChanged.connect(self.trigger_search)
        self.search_bar.chk_match_case.stateChanged.connect(self.trigger_search)

        # Page HUD
        self.page_hud = PageHUD(self)
        self.page_hud.setParent(self.viewport())
        self.page_hud.setVisible(False)
        # Remove invalid z-index property (not supported in Qt stylesheets)
        self.page_hud.btn_jump.clicked.connect(self._hud_jump_requested)
        self.page_hud.line_edit.returnPressed.connect(self._hud_jump_requested)

        # Viewer toolbar
        self.viewer_toolbar = QFrame(self.viewport())
        self.viewer_toolbar.setStyleSheet("""
            background-color: rgba(30, 30, 30, 200);
            border-radius: 8px;
            color: white;
            padding: 4px;
        """)
        toolbar_layout = QHBoxLayout(self.viewer_toolbar)
        toolbar_layout.setContentsMargins(8, 4, 8, 4)

        # Subscribe to global theme changes
        self.bus.theme_changed.connect(self._on_global_theme_changed)
        # Subscribe to display settings changes from SourceViewerHost toolbar
        self.bus.gui_action_requested.connect(self._on_gui_action)

        self.data_select_btn = QPushButton("Data Select", self.viewer_toolbar)
        self.data_select_btn.setCheckable(True)
        self.data_select_btn.setToolTip("Drag over a chart or table: save it as a chart card, approximate its data with a vision model, or send a table to the Data Dock")
        self.data_select_btn.setStyleSheet("""
            background: #285e61;
            color: white;
            border-radius: 4px;
            padding: 2px 8px;
        """)
        self.data_select_btn.toggled.connect(self._set_data_select_mode)
        toolbar_layout.addWidget(self.data_select_btn)

        self.reading_mode_btn = QPushButton("Reading Mode", self.viewer_toolbar)
        self.reading_mode_btn.setCheckable(True)
        self.reading_mode_btn.setToolTip("Read this PDF one word at a time")
        self.reading_mode_btn.setStyleSheet("""
            background: #3b4a6b;
            color: white;
            border-radius: 4px;
            padding: 2px 8px;
        """)
        self.reading_mode_btn.clicked.connect(self.toggle_reading_mode)
        toolbar_layout.addWidget(self.reading_mode_btn)

        self.viewer_toolbar.setLayout(toolbar_layout)
        self.viewer_toolbar.setVisible(True)
        self.reading_controller = ReadingModeController(app_context=app_context, parent=self)
        self.reading_widget = ReadingModeWidget(self.viewport())
        self.reading_widget.hide()
        self.reading_widget.exit_requested.connect(self.exit_reading_mode)
        self.reading_widget.play_pause_requested.connect(self.reading_controller.toggle)
        self.reading_widget.previous_word_requested.connect(lambda: self.reading_controller.step_words(-1))
        self.reading_widget.next_word_requested.connect(lambda: self.reading_controller.step_words(1))
        self.reading_widget.previous_sentence_requested.connect(lambda: self.reading_controller.step_sentence(-1))
        self.reading_widget.next_sentence_requested.connect(lambda: self.reading_controller.step_sentence(1))
        self.reading_widget.speed_changed.connect(self.reading_controller.set_wpm)
        self.reading_widget.seek_requested.connect(self.reading_controller.seek_token)
        self.reading_controller.token_changed.connect(self._on_reading_token_changed)
        self.reading_controller.stream_changed.connect(self._on_reading_stream_changed)
        self.reading_controller.playing_changed.connect(self.reading_widget.set_playing)
        self.reading_controller.speed_changed.connect(self.reading_widget.set_speed)
        self.reading_controller.error.connect(self._on_reading_error)
        try:
            self.reading_widget.apply_theme(ThemeManager().get_theme())
        except Exception:
            pass
        self._zoom_in_sc = QShortcut(QKeySequence("Ctrl+="), self)
        self._zoom_in_sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._zoom_in_sc.activated.connect(self.zoom_in)
        self._zoom_in_sc.activatedAmbiguously.connect(self.zoom_in)
        self._zoom_out_sc = QShortcut(QKeySequence("Ctrl+-"), self)
        self._zoom_out_sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._zoom_out_sc.activated.connect(self.zoom_out)
        self._zoom_out_sc.activatedAmbiguously.connect(self.zoom_out)

        self.copy_shortcut = QShortcut(QKeySequence("Ctrl+C"), self)
        self.copy_shortcut.activated.connect(self.copy_to_clipboard)

        self.bus.document_opened.connect(self._on_document_opened_event)
        self.bus.project_clearing_started.connect(self._on_project_clearing_started)
        self.bus.document_action_requested.connect(self._handle_doc_action)

    def _handle_doc_action(self, intent: DocumentIntent, payload: DocumentPayload):
        if intent == DocumentIntent.RELOAD_PAGE:
            if payload.page_num is not None:
                self.reload_page(payload.page_num)
        elif intent == DocumentIntent.JUMP_TO_LOCATION:
            self._jump_to_location(payload.page_num, payload.rects)

    def _on_document_opened_event(self, event: DocumentEvent, payload: DocumentEventPayload):
        if event == DocumentEvent.DOCUMENT_OPENED and (payload.source_type or "pdf") == "pdf":
            self._on_document_opened(payload.path, payload.doc, payload.needs_ocr)

    def _on_document_opened(self, path: str, doc: object, needs_ocr: bool):
        """Catches the document from the background service and renders it."""
        self.pdf_path = path
        self.load_document(doc)

        if needs_ocr:
            self.bus.document_action_requested.emit(
                DocumentIntent.SHOW_OCR_BANNER,
                DocumentPayload(path=path)
            )

    def _on_project_clearing_started(self, event: ProjectEvent, payload: ProjectEventPayload):
        if event == ProjectEvent.CLEARING_STARTED:
            self._clear_viewer()

    def _clear_viewer(self):
        """Wipes the viewer cleanly when a new project loads."""
        self.project_highlights.clear()
        self.document_links.clear()
        self.annot_manager.clear_selection()
        self.clear_search_highlights()
        if hasattr(self, 'scene') and self.scene:
            self.scene.clear()
        self.page_placeholders.clear()
        self.page_pixmaps.clear()
        self.page_rects = []
        self.current_links = []
        self.page_links = {}
        self.search_hits.clear()
        self.doc = None
        if hasattr(self, "reading_widget") and self.reading_widget.isVisible():
            self.exit_reading_mode(jump_to_position=False)

    def _doc_valid(self):
        """Return True only when self.doc exists and is not closed."""
        return self.doc is not None and not self.doc.is_closed

    def update_theme(self, theme):
        self.search_bar.update_theme(theme)
        self.setBackgroundBrush(QBrush(QColor(theme['canvas'])))
        if hasattr(self, "reading_widget"):
            self.reading_widget.apply_theme(theme)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'viewer_toolbar') and self.viewer_toolbar.isVisible():
            self.viewer_toolbar.adjustSize()
            self.viewer_toolbar.move(20, 20)
        if hasattr(self, 'search_bar') and self.search_bar.isVisible():
            self._position_search_bar()
        if hasattr(self, 'reading_widget') and self.reading_widget.isVisible():
            self.reading_widget.setGeometry(self.viewport().rect())
            self.reading_widget.raise_()
        # Position HUD in bottom left
        if hasattr(self, 'page_hud') and self.page_hud.isVisible():
            self.page_hud.move(20, self.viewport().height() - self.page_hud.height() - 20)

    def toggle_search_bar(self):
        if self.search_bar.isVisible():
            self.search_bar.hide()
            self.clear_search_highlights()
            self.search_hits.clear()
            self.search_phrase_hits.clear()
            self.current_search_text = ""
        else:
            # Apply current theme before making visible so bar is never unstyled
            try:
                from gui.theme.theme import ThemeManager
                self.search_bar.update_theme(ThemeManager().get_theme())
            except Exception:
                pass
            self.search_bar.show()
            self._position_search_bar()
            self.search_bar.raise_()
            self.search_bar.search_input.setFocus()
            self.search_bar.search_input.selectAll()

    def _position_search_bar(self):
        margin = 12
        vp = self.viewport()
        viewport_width = max(0, vp.width())
        available_width = max(220, viewport_width - (margin * 2))
        bar_width = min(720, available_width)
        compact = bar_width < 430
        if hasattr(self.search_bar, "set_compact_mode"):
            self.search_bar.set_compact_mode(compact)
        self.search_bar.setFixedWidth(bar_width)
        self.search_bar.adjustSize()
        x_pos = max(margin, viewport_width - self.search_bar.width() - margin)
        # Position below viewer toolbar (which sits at y=20, ~32px tall) to avoid overlap
        toolbar_bottom = 60 if (hasattr(self, "viewer_toolbar") and self.viewer_toolbar.isVisible()) else margin
        self.search_bar.move(x_pos, toolbar_bottom)

    def _on_search_text_changed(self, text):
        self.search_debounce_timer.start(400)

    def _on_search_return_pressed(self):
        if self.search_debounce_timer.isActive():
            self.search_debounce_timer.stop()
            self.trigger_search()
        else:
            self.next_search_hit()

    def trigger_search(self):
        text = self.search_bar.search_input.text().strip()
        scope = self.search_bar.scope_combo.currentText()
        match_case = self.search_bar.chk_match_case.isChecked()

        if (text == self.current_search_text and
            scope == self.current_search_scope and
            match_case == self.current_match_case):
            return

        self.current_search_scope = scope
        self.current_match_case = match_case
        self.execute_search(text, scope, match_case)

    @staticmethod
    def _is_separator_quad(page, quad) -> bool:
        """Return True if this quad lands inside a decorative separator or citation-only line.

        Three checks:
        1. Hairline height (<2 PDF points) — graphic rule, not text.
        2. Full-width band is dominated by non-alphanumeric chars (dashes, box-drawing, etc.).
        3. The line contains no words with 3+ letters — catches citation-only fragments
           like "207 U. S. 564" or "(2023) 557" that are inline hyperlink artifacts in
           court opinion PDFs, which would otherwise pass the alphanumeric ratio test.
        """
        import re as _re
        rect = quad.rect
        if rect.height < 2.0:
            return True
        page_w = page.rect.width
        band = fitz.Rect(0, rect.y0 - 1, page_w, rect.y1 + 1)
        line_text = page.get_text("text", clip=band).strip()
        if not line_text:
            return False
        alnum = sum(c.isalnum() for c in line_text)
        if (alnum / len(line_text)) < 0.20:
            return True
        # Check for repeated-punctuation leader lines (TOC dots/dashes: "Smith ... 2023 ... 45").
        # Any non-word, non-space char repeated 4+ times consecutively marks a decorative leader.
        if _re.search(r'([^\w\s])\1{3,}', line_text):
            return True
        # Check if line has any real word (3+ consecutive alphabetic characters).
        # Citation fragments like "207 U. S. 564" have no such words and should be skipped.
        return not bool(_re.search(r"[A-Za-z]{3,}", line_text))

    @staticmethod
    def _group_quads_into_phrase_hits(pdf_path, page_num, quads, start_idx):
        """Group consecutive quads from the same page into per-phrase-occurrence groups.

        PyMuPDF returns multiple quads for a single phrase occurrence when the text
        wraps across lines. Grouping by proximity lets the hit counter reflect actual
        phrase occurrences rather than individual rect fragments.

        Each returned group is: {'pdf', 'page', 'hit_indices': [idx, ...], 'first_rect'}.
        hit_indices are indices into the flat self.search_hits list.
        """
        if not quads:
            return []
        groups = []
        current_indices = [start_idx]
        for i, q in enumerate(quads[1:], 1):
            prev = quads[i - 1]
            if q.rect.y0 <= prev.rect.y1 + 25:
                current_indices.append(start_idx + i)
            else:
                groups.append({
                    'pdf': pdf_path,
                    'page': page_num,
                    'hit_indices': list(current_indices),
                    'first_rect': quads[current_indices[0] - start_idx].rect,
                })
                current_indices = [start_idx + i]
        groups.append({
            'pdf': pdf_path,
            'page': page_num,
            'hit_indices': list(current_indices),
            'first_rect': quads[current_indices[0] - start_idx].rect,
        })
        return groups

    def execute_search(self, text, scope, match_case):
        self.search_hits = []
        self.search_phrase_hits = []
        self._current_hit_indices = set()
        self.current_hit_index = -1
        self.current_search_text = text

        if not text:
            self.clear_search_highlights()
            self.search_bar.update_hits(0, 0)
            return

        pdfs_to_search = []
        if scope == "Entire Project":
            from gui.utils.document_helpers import active_pdf_paths
            pm = self._app_ctx.project_manager if self._app_ctx else None
            if pm:
                pdfs_to_search = active_pdf_paths(pm)
        else:
            if getattr(self, "pdf_path", None):
                pdfs_to_search = [self.pdf_path]

        # Minimal flags: no TEXT_PRESERVE_WHITESPACE so PyMuPDF normalises internal
        # PDF whitespace for better multi-word phrase matching.
        flags = 0
        if match_case:
            flags |= getattr(fitz, "TEXT_MATCH_CASE", 4)

        pm = self._app_ctx.project_manager if self._app_ctx else None
        for pdf_path in pdfs_to_search:
            doc = pm.get_doc(pdf_path) if pm else None
            if not doc:
                continue
            for page_num in range(len(doc)):
                page = doc.load_page(page_num)
                try:
                    quads = page.search_for(text, max=999, quads=True, flags=flags)
                except TypeError:
                    quads = page.search_for(text, quads=True, flags=flags)
                start_idx = len(self.search_hits)
                # Filter hairline graphic rules and text-based decorative separators
                quads = [q for q in quads if not self._is_separator_quad(page, q)]
                for q in quads:
                    self.search_hits.append({'pdf': pdf_path, 'page': page_num, 'rect': q.rect})
                self.search_phrase_hits.extend(
                    self._group_quads_into_phrase_hits(pdf_path, page_num, quads, start_idx)
                )

        if self.search_phrase_hits:
            self.current_hit_index = 0
            self._current_hit_indices = set(self.search_phrase_hits[0]['hit_indices'])
            self.search_bar.update_hits(1, len(self.search_phrase_hits))
            self.navigate_to_current_hit()
        else:
            self.clear_search_highlights()
            self.search_bar.update_hits(0, 0)

    def next_search_hit(self):
        if not self.search_phrase_hits: return
        self.current_hit_index = (self.current_hit_index + 1) % len(self.search_phrase_hits)
        self.search_bar.update_hits(self.current_hit_index + 1, len(self.search_phrase_hits))
        self.navigate_to_current_hit()

    def prev_search_hit(self):
        if not self.search_phrase_hits: return
        self.current_hit_index = (self.current_hit_index - 1) % len(self.search_phrase_hits)
        self.search_bar.update_hits(self.current_hit_index + 1, len(self.search_phrase_hits))
        self.navigate_to_current_hit()

    def navigate_to_current_hit(self):
        if not self.search_phrase_hits or self.current_hit_index < 0: return

        phrase = self.search_phrase_hits[self.current_hit_index]
        self._current_hit_indices = set(phrase['hit_indices'])
        hit = {'pdf': phrase['pdf'], 'page': phrase['page'], 'rect': phrase['first_rect']}

        if hit['pdf'] != getattr(self, "pdf_path", None):
            self.pending_search_jump = hit
            self.bus.document_action_requested.emit(
                DocumentIntent.OPEN,
                DocumentPayload(path=hit['pdf'])
            )
        else:
            self.render_search_highlights()
            page_num = hit['page']
            if page_num < len(self.page_pixmaps):
                self._execute_search_jump(hit)
            else:
                self.pending_search_jump = hit

    def clear_search_highlights(self):
        for h in self.search_highlight_items:
            try:
                if h.scene():
                    self.scene.removeItem(h)
            except RuntimeError:
                pass
        self.search_highlight_items.clear()

    def render_search_highlights(self):
        self.clear_search_highlights()
        if not self.search_hits: return
        for page_num in range(len(self.page_pixmaps)):
            self._apply_search_highlights_to_page(page_num, self.page_pixmaps[page_num])

    def _apply_search_highlights_to_page(self, page_num, page_item):
        current_pdf = getattr(self, "pdf_path", "")
        current_hit_indices = getattr(self, "_current_hit_indices", set())

        for i, hit in enumerate(self.search_hits):
            if hit['pdf'] == current_pdf and hit['page'] == page_num:
                r = hit['rect']
                z = self.base_zoom
                qt_rect = QRectF(r.x0 * z, r.y0 * z, (r.x1 - r.x0) * z, (r.y1 - r.y0) * z)
                h_item = QGraphicsRectItem(qt_rect, page_item)
                if i in current_hit_indices:
                    h_item.setBrush(QBrush(QColor(255, 165, 0, 150)))
                    h_item.setPen(QPen(QColor(255, 140, 0), 2))
                    h_item.setZValue(10)
                else:
                    h_item.setBrush(QBrush(QColor(255, 255, 0, 100)))
                    h_item.setPen(QPen(Qt.PenStyle.NoPen))
                    h_item.setZValue(5)
                self.search_highlight_items.append(h_item)



    def load_document(self, doc):
        if doc is None:
            return
        self.project_highlights.clear()
        self.document_links.clear()
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait()

        self.doc = doc
        self.annot_manager.clear_selection()
        self.clear_search_highlights()
        self.scene.clear()
        self.page_placeholders.clear()
        self.page_pixmaps.clear()
        self.pending_jump = None
        self.current_links = []
        self.page_links = {}

        self.page_rects = []
        self.page_placeholders = []
        self.page_pixmaps = []
        y_offset = 0
        for i in range(len(self.doc)):
            page = self.doc.load_page(i)
            rect = page.rect
            width = rect.width * self.base_zoom
            height = rect.height * self.base_zoom
            page_rect = QRectF(0, y_offset, width, height)
            self.page_rects.append(page_rect)

            placeholder = QGraphicsRectItem(page_rect)
            placeholder.setBrush(self._get_placeholder_brush())
            placeholder.setPen(QPen(Qt.PenStyle.NoPen))
            placeholder.setZValue(0)
            self.scene.addItem(placeholder)
            self.page_placeholders.append(placeholder)

            # Pre-allocate empty pixmap items
            pixmap_item = QGraphicsPixmapItem()
            pixmap_item.setPos(page_rect.topLeft())
            pixmap_item.setZValue(1)
            pixmap_item.setVisible(False)
            self.scene.addItem(pixmap_item)
            self.page_pixmaps.append(pixmap_item)

            y_offset += height + 20
        self.scene.setSceneRect(self.scene.itemsBoundingRect())

        self.rendered_pages = set()
        self.pages_in_flight = set()
        self.render_queue = Queue()
        current_theme = ThemeManager().get_theme()
        # Use the viewer's locally stored path!
        self.worker = RenderWorker(
            getattr(self, 'pdf_path', None), 
            self.base_zoom, 
            self.render_queue, 
            pixel_ratio=self._get_dpi_scale(),
            theme_mode_enabled=getattr(self, 'theme_mode_enabled', False),
            theme_colors=current_theme
        )
        self.worker.page_ready.connect(self._on_page_ready)
        self.worker.start()

        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        QTimer.singleShot(0, self._on_scroll)
        # Failsafe: force call to _on_scroll to ensure render_queue is filled
        self._on_scroll()

        # Reset HUD page tracking to avoid out-of-range errors
        self._last_hud_page = 0
        self.reading_position.document_loaded()

        # Show and update HUD
        self.page_hud.setVisible(True)
        self.page_hud.update_hud(1, len(self.doc))
        self.resizeEvent(None)
        if hasattr(self, "reading_mode_btn"):
            self.reading_mode_btn.setChecked(False)
        if hasattr(self, "reading_widget"):
            self.reading_controller.pause()
            self.reading_widget.hide()
        return True
    def swap_document_handle(self, new_doc):
        """Safely updates the document handle and restarts the background thread."""
        # 1. Stop the active render thread safely
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait()

        self.doc = new_doc

        # 2. Clear out the old render queue to prevent stale requests
        while not self.render_queue.empty():
            try:
                self.render_queue.get_nowait()
            except:
                break
        current_theme = ThemeManager().get_theme()
        # 3. Restart the background worker with the fresh document handle
        self.worker = RenderWorker(
            getattr(self, 'pdf_path', None), 
            self.base_zoom, 
            self.render_queue, 
            pixel_ratio=self._get_dpi_scale(),
            theme_mode_enabled=getattr(self, 'theme_mode_enabled', False),
            theme_colors=current_theme
        )
        self.worker.page_ready.connect(self._on_page_ready)
        self.worker.start()

        # 4. Force re-render of currently visible pages (so the deleted highlight disappears)
        self.rendered_pages.clear()
        self._on_scroll()
    def rotate_view(self):
        """Rotates the native view by 90 degrees cleanly."""
        self.rotate(90)
    def _on_page_ready(self, page_num, qimage):
        """Callback for when the background RenderWorker finishes a page."""
        if not self._doc_valid() or not (0 <= page_num < len(self.page_pixmaps)):
            return

        try:
            from PySide6.QtGui import QPixmap
            from PySide6.QtCore import QTimer
            if getattr(self, 'dark_mode_enabled', False):
                qimage.invertPixels(QImage.InvertMode.InvertRgb)
            pixmap = QPixmap.fromImage(qimage)
            self._page_bytes = qimage.sizeInBytes()   # read by the memory manager
            self.page_pixmaps[page_num].setPixmap(pixmap)
            self.page_pixmaps[page_num].setVisible(True)
            self.page_pixmaps[page_num].setZValue(1)
            self.page_placeholders[page_num].setVisible(False)

            if hasattr(self, 'rendered_pages'):
                self.rendered_pages.add(page_num)
            if hasattr(self, 'pages_in_flight'):
                self.pages_in_flight.discard(page_num)

            # 🔥 Cleanly render highlights using the new memory manager
            self._draw_standard_highlights(page_num, self.page_pixmaps[page_num])

            # Check if there is a pending jump waiting for this page to finish rendering
            if getattr(self, 'pending_jump', None) and self.pending_jump[0] == page_num:
                p_num, a_id = self.pending_jump
                self.pending_jump = None
                QTimer.singleShot(100, lambda: self._execute_jump(p_num, a_id))

            # Check if there is a pending search jump waiting for this page to finish rendering
            if getattr(self, 'pending_search_jump', None) and self.pending_search_jump['page'] == page_num:
                s_hit = self.pending_search_jump
                self.pending_search_jump = None
                QTimer.singleShot(100, lambda: self._execute_search_jump(s_hit))

        except Exception as e:
            print(f"Error handling ready page {page_num}: {e}")

        if self.search_hits:       # a citation's rectangles have no search text
            self._apply_search_highlights_to_page(page_num, self.page_pixmaps[page_num])

        if self.pending_jump and self.pending_jump[0] == page_num:
            p_num, a_id = self.pending_jump
            self.pending_jump = None
            QTimer.singleShot(100, lambda: self._execute_jump(p_num, a_id))

        if self.pending_search_jump and self.pending_search_jump['page'] == page_num:
            s_hit = self.pending_search_jump
            self.pending_search_jump = None
            QTimer.singleShot(100, lambda: self._execute_search_jump(s_hit))
    def _on_scroll(self, *args):
        # Determine which pages are visible in the viewport
        if not self.page_rects:
            return
        viewport_rect = self.viewport().rect()
        scene_rect = self.mapToScene(viewport_rect).boundingRect()
        visible_indices = []
        for i, page_rect in enumerate(self.page_rects):
            if page_rect.intersects(scene_rect):
                visible_indices.append(i)

        # Expand to ±2 page buffer
        buffer_indices = set()
        for idx in visible_indices:
            for offset in range(-2, 3):
                buf_idx = idx + offset
                if 0 <= buf_idx < len(self.page_rects):
                    buffer_indices.add(buf_idx)

        # Render buffered pages if not already rendered or in flight
        for idx in buffer_indices:
            if idx >= len(self.page_pixmaps):
                continue
            pixmap_item = self.page_pixmaps[idx]
            # If pixmap is empty (not just None), request render
            if (pixmap_item.pixmap().isNull() or not pixmap_item.isVisible()) and idx not in self.pages_in_flight:
                self.render_queue.put(idx)
                self.pages_in_flight.add(idx)

        # VRAM free: use min/max buffer boundaries
        if buffer_indices:
            min_buf = min(buffer_indices)
            max_buf = max(buffer_indices)
            for i in list(self.rendered_pages):
                if i < min_buf - 2 or i > max_buf + 2:
                    if i < len(self.page_pixmaps):
                        self.page_pixmaps[i].setPixmap(QPixmap())
                        self.page_pixmaps[i].setVisible(False)
                        self.page_placeholders[i].setVisible(True)
                        self.page_placeholders[i].setBrush(self._get_placeholder_brush())
                        self.page_placeholders[i].setZValue(0)
                        self.rendered_pages.discard(i)

        # HUD: update if page changed
        if visible_indices:
            current_page = visible_indices[0]
            # Clamp current_page to valid range
            if not self._doc_valid():
                return
            if current_page >= len(self.doc):
                current_page = len(self.doc) - 1
            if current_page < 0:
                current_page = 0
            if not hasattr(self, '_last_hud_page') or self._last_hud_page != current_page:
                self.page_hud.update_hud(current_page + 1, len(self.doc))
                self._last_hud_page = current_page
                self.reading_position.page_changed(current_page)
    def _hud_jump_requested(self):
        try:
            text = self.page_hud.line_edit.text()
            page = int(text) - 1
            if page < 0:
                page = 0
            if page >= len(self.doc):
                page = len(self.doc) - 1
            self.jump_to_page(page)
            # Force scroll bar to update and HUD to refresh
            QTimer.singleShot(0, self._on_scroll)
        except Exception:
            pass


    def reload_page(self, page_num):
        if not self._doc_valid() or page_num < 0 or page_num >= len(self.page_pixmaps): return
        self.page_pixmaps[page_num].setPixmap(QPixmap.fromImage(self._page_image(page_num)))
        # Registered so viewport eviction can release it again.
        if hasattr(self, 'rendered_pages'):
            self.rendered_pages.add(page_num)

    def release_rendered_pages(self):
        """Memory manager trim: drop all page pixmaps, re-render the visible ones."""
        for index in list(getattr(self, 'rendered_pages', ()) or ()):
            if index < len(self.page_pixmaps):
                self.page_pixmaps[index].setPixmap(QPixmap())
                self.page_pixmaps[index].setVisible(False)
                self.page_placeholders[index].setVisible(True)
        if hasattr(self, 'rendered_pages'):
            self.rendered_pages.clear()
        if self._doc_valid():
            self._on_scroll()

    def _page_image(self, page_num):
        """Render one page on this thread under the shared pixel cap."""
        theme = ThemeManager().get_theme() if getattr(self, 'theme_mode_enabled', False) else None
        img = render_page_image(self.doc.load_page(page_num), self.base_zoom, self._get_dpi_scale(), theme)
        if getattr(self, 'dark_mode_enabled', False):
            img.invertPixels(QImage.InvertMode.InvertRgb)
        self._page_bytes = img.sizeInBytes()   # read by the memory manager
        return img
    def toggle_theme_mode(self):
        """Apply theme mode (use app theme colors)."""
        self.dark_mode_enabled = False
        self.theme_mode_enabled = not self.theme_mode_enabled
        self._force_full_rerender()

    def toggle_dark_mode(self):
        """Apply dark mode (invert colors)."""
        self.theme_mode_enabled = False
        self.dark_mode_enabled = not self.dark_mode_enabled

        if not self._doc_valid() or not self.page_pixmaps:
            return

        for pixmap_item in self.page_pixmaps:
            if pixmap_item is None:
                continue
            pixmap = pixmap_item.pixmap()
            if pixmap.isNull():
                continue
            img = pixmap.toImage()
            img.invertPixels(QImage.InvertMode.InvertRgb)
            pixmap_item.setPixmap(QPixmap.fromImage(img))
        self._update_placeholders()

    def _on_gui_action(self, event, payload):
        """Handle display settings changes from SourceViewerHost toolbar."""
        from core.events.domains.gui_events import GuiEvent
        if event == GuiEvent.SOURCE_VIEWER_SETTINGS_CHANGED:
            settings = getattr(payload, 'settings', None)
            if settings:
                previous = (self.dark_mode_enabled, self.theme_mode_enabled)
                self.dark_mode_enabled = getattr(settings, 'dark_mode_enabled', False)
                self.theme_mode_enabled = getattr(settings, 'theme_mode_enabled', False)
                if previous != (self.dark_mode_enabled, self.theme_mode_enabled):
                    self._force_full_rerender()
    def _get_placeholder_brush(self):
        from PySide6.QtGui import QBrush, QColor
        if getattr(self, 'theme_mode_enabled', False):
            from gui.theme.theme import ThemeManager
            theme = ThemeManager().get_theme()
            return QBrush(QColor(theme.get('canvas', '#1a1a1a')))
        elif getattr(self, 'dark_mode_enabled', False):
            return QBrush(QColor(40, 40, 40)) # Dark gray
        return QBrush(QColor(240, 240, 240)) # Default light gray
        
    def _update_placeholders(self):
        brush = self._get_placeholder_brush()
        for p in getattr(self, 'page_placeholders', []):
            if p is not None:
                p.setBrush(brush)
    def _on_global_theme_changed(self, event_type, new_theme):
        if hasattr(self, "reading_widget"):
            self.reading_widget.apply_theme(new_theme)
        if getattr(self, 'theme_mode_enabled', False):
            self._force_full_rerender()

    def toggle_reading_mode(self, checked=None):
        if getattr(self, "reading_widget", None) and self.reading_widget.isVisible():
            self.exit_reading_mode()
        else:
            self.enter_reading_mode()

    def enter_reading_mode(self):
        if not self._doc_valid():
            self._status_tip("Open a PDF before starting Reading Mode.")
            if hasattr(self, "reading_mode_btn"):
                self.reading_mode_btn.setChecked(False)
            return
        self.annot_manager.clear_selection()
        if getattr(self, "data_select_btn", None) and self.data_select_btn.isChecked():
            self.data_select_btn.setChecked(False)
        if getattr(self, "search_bar", None) and self.search_bar.isVisible():
            self.toggle_search_bar()

        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self._reading_prev_scroll_policies = (
            self.verticalScrollBarPolicy(),
            self.horizontalScrollBarPolicy(),
        )
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.page_hud.setVisible(False)
        self.reading_widget.setGeometry(self.viewport().rect())
        self.reading_widget.apply_theme(ThemeManager().get_theme())
        self.reading_widget.show()
        self.reading_widget.raise_()
        self.reading_widget.setFocus()
        loaded = self.reading_controller.load_pdf(getattr(self, "pdf_path", "") or "", self.doc)
        self.reading_widget.set_tokens(self.reading_controller.tokens)
        if hasattr(self, "reading_mode_btn"):
            self.reading_mode_btn.setChecked(True)
        if loaded:
            self._status_tip("Reading Mode ready.")

    def exit_reading_mode(self, jump_to_position=True):
        if not getattr(self, "reading_widget", None):
            return
        self.reading_controller.pause()
        current_token = self.reading_controller.current_token()
        self.reading_widget.hide()
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        previous_policies = getattr(self, "_reading_prev_scroll_policies", None)
        if previous_policies:
            self.setVerticalScrollBarPolicy(previous_policies[0])
            self.setHorizontalScrollBarPolicy(previous_policies[1])
        if self._doc_valid():
            self.page_hud.setVisible(True)
        if hasattr(self, "reading_mode_btn"):
            self.reading_mode_btn.setChecked(False)
        if jump_to_position and current_token is not None:
            self.jump_to_page(current_token.page_num)
        self.setFocus()

    def _on_reading_stream_changed(self, total):
        self.reading_widget.set_tokens(self.reading_controller.tokens)

    def _on_reading_token_changed(self, token, index, total):
        self.reading_widget.show_token(token, index, total)

    def _on_reading_error(self, message):
        if hasattr(self, "reading_widget"):
            self.reading_widget.set_empty_message(message)
        self._status_tip(message)

    def _force_full_rerender(self):
        """Cleans out the cache and forces a fresh pass for the new theme."""
        if not self._doc_valid():
            return
            
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait()
            
        while not self.render_queue.empty():
            try:
                self.render_queue.get_nowait()
            except:
                break
                
        self.rendered_pages.clear()
        if hasattr(self, 'pages_in_flight'):
            self.pages_in_flight.clear()
            
        # --- FIX: Empty out the old images so the engine is forced to re-render ---
        from PySide6.QtGui import QPixmap
        for i, p_item in enumerate(self.page_pixmaps):
            if p_item is not None:
                p_item.setPixmap(QPixmap()) 
                p_item.setVisible(False)
                if i < len(self.page_placeholders):
                    self.page_placeholders[i].setVisible(True)
        
        # --- FIX: Color coordinate the unrendered background boxes ---
        self._update_placeholders()
            
        current_theme = ThemeManager().get_theme()
        
        self.worker = RenderWorker(
            getattr(self, 'pdf_path', None), 
            self.base_zoom, 
            self.render_queue, 
            pixel_ratio=self._get_dpi_scale(),
            theme_mode_enabled=getattr(self, 'theme_mode_enabled', False),
            theme_colors=current_theme
        )
        self.worker.page_ready.connect(self._on_page_ready)
        self.worker.start()
        
        # Trigger scroll event to enqueue currently visible pages
        self._on_scroll()
    def _set_data_select_mode(self, enabled):
        self._data_select_active = bool(enabled)
        if enabled:
            self.annot_manager.clear_selection()
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
            self._status_tip("Drag a rectangle around a table or chart.")
        else:
            self._clear_data_select_rect()
            self._data_select_start = None
            self._data_select_page = None
            self._data_select_page_item = None
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)

    def _handle_data_dock_intent(self, intent, payload):
        if intent == DataDockIntent.SELECT_PDF_REGION:
            self._data_select_request_id = getattr(payload, "request_id", None)
            self.data_select_btn.setChecked(True)
            self.raise_()
            self.setFocus()
        elif intent == DataDockIntent.CANCEL_PDF_REGION_SELECTION:
            request_id = getattr(payload, "request_id", None)
            if not request_id or request_id == self._data_select_request_id:
                self._data_select_request_id = None
                self.data_select_btn.setChecked(False)

    def _status_tip(self, message):
        try:
            self.bus.status_message_requested.emit(message, 3000)
        except Exception:
            pass

    def _start_data_rect_selection(self, event):
        scene_pos = self._event_scene_pos(event)
        page_idx, page_item = self.annot_manager._get_page_at_pos(scene_pos)
        if page_idx == -1 or page_item is None:
            self._status_tip("Start the drag on a PDF page.")
            return False
        self._clear_data_select_rect()
        self._data_select_start = scene_pos
        self._data_select_page = page_idx
        self._data_select_page_item = page_item
        self._data_select_rect_item = QGraphicsRectItem(QRectF(scene_pos, scene_pos).normalized())
        self._data_select_rect_item.setBrush(QBrush(QColor(20, 184, 166, 45)))
        self._data_select_rect_item.setPen(QPen(QColor(20, 184, 166), 2, Qt.PenStyle.DashLine))
        self._data_select_rect_item.setZValue(2000)
        self.scene.addItem(self._data_select_rect_item)
        return True

    def _update_data_rect_selection(self, event):
        if self._data_select_rect_item is None or self._data_select_start is None:
            return
        scene_pos = self._event_scene_pos(event)
        self._data_select_rect_item.setRect(QRectF(self._data_select_start, scene_pos).normalized())

    def _finish_data_rect_selection(self, event):
        if self._data_select_rect_item is None or self._data_select_page_item is None:
            return
        scene_rect = self._data_select_rect_item.rect().normalized()
        page_idx = self._data_select_page
        page_item = self._data_select_page_item
        local_rect = page_item.mapFromScene(scene_rect).boundingRect()
        pdf_rect = fitz.Rect(
            local_rect.left() / self.base_zoom,
            local_rect.top() / self.base_zoom,
            local_rect.right() / self.base_zoom,
            local_rect.bottom() / self.base_zoom,
        )
        self._clear_data_select_rect()
        request_id = self._data_select_request_id
        pdf_path = getattr(self, "pdf_path", "") or ""
        if not pdf_path:
            self._status_tip("PDF data selection service is unavailable.")
            return
        bbox = [float(pdf_rect.x0), float(pdf_rect.y0), float(pdf_rect.x1), float(pdf_rect.y1)]
        if request_id:
            region = PdfRegion(pdf_path, page_idx, bbox, request_id=request_id)
            self.bus.pdf_data_selection_ready.emit(request_id, region)
            self._status_tip("PDF region captured for Data Dock.")
            self._data_select_request_id = None
            return
        service = getattr(self._app_ctx, "pdf_data_selection_service", None)
        if not service:
            self._status_tip("PDF data selection service is unavailable.")
            return
        try:
            result = service.inspect(pdf_path, page_idx, bbox)
        except Exception as exc:
            self._status_tip(f"Data selection failed: {exc}")
            return
        self.bus.pdf_data_selection_ready.emit(None, result)
        from gui.components.capture_actions import handle_capture
        handle_capture(self._app_ctx, result, self)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._data_select_active:
            request_id = self._data_select_request_id
            self._data_select_request_id = None
            self.data_select_btn.setChecked(False)
            if request_id:
                self.bus.pdf_data_selection_ready.emit(request_id, None)
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        request_id = self._data_select_request_id
        self._data_select_request_id = None
        if request_id:
            self.bus.pdf_data_selection_ready.emit(request_id, None)
        try:
            self.bus.data_dock_action_requested.disconnect(self._handle_data_dock_intent)
        except (RuntimeError, TypeError):
            pass
        super().closeEvent(event)

    def _clear_data_select_rect(self):
        if self._data_select_rect_item is not None:
            try:
                self.scene.removeItem(self._data_select_rect_item)
            except Exception:
                pass
        self._data_select_rect_item = None

    def mousePressEvent(self, event):
        is_shift = event.modifiers() == Qt.KeyboardModifier.ShiftModifier
        is_right = event.button() == Qt.MouseButton.RightButton
        is_left = event.button() == Qt.MouseButton.LeftButton
        is_data_select = bool(getattr(self, "data_select_btn", None) and self.data_select_btn.isChecked())

        if is_left and is_data_select:
            if self._start_data_rect_selection(event):
                event.accept()
            return

        # Handle PDF links before selection/annotation behavior.
        if is_left and self._doc_valid():
            scene_pos = self._event_scene_pos(event)
            if self.link_hover.click(scene_pos):
                event.accept()
                return
            link = self._get_link_at_scene_pos(scene_pos)
            if link:
                if self._open_link_target(link):
                    return
            if not is_shift and self.note_hits.press(scene_pos):
                event.accept()
                return

        if is_right and self.annot_manager.has_selection():
            scene_pos = self._event_scene_pos(event)
            if self.annot_manager.is_pos_in_selection(scene_pos):
                self.annot_manager.show_context_menu(event.globalPosition().toPoint())
                return

        if is_right or (is_left and is_shift):
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
            self.annot_manager.start_selection(event)
            return

        if is_left:
            scene_pos = self._event_scene_pos(event)

            if self.annot_manager.has_selection() and not self.annot_manager.is_pos_in_selection(scene_pos):
                self.annot_manager.clear_selection()

            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            page_idx, page_item = self.annot_manager._get_page_at_pos(scene_pos)

            if page_idx != -1 and self._doc_valid():
                local_pos = page_item.mapFromScene(scene_pos)
                pdf_x, pdf_y = local_pos.x() / self.base_zoom, local_pos.y() / self.base_zoom
                point = fitz.Point(pdf_x, pdf_y)
                try:
                    page = self.doc.load_page(page_idx)
                    for annot in page.annots():
                        # 🔥 Expand the hitbox slightly to make thin lines easier to click
                        hitbox = annot.rect + (-2, -2, 2, 2)

                        if hitbox.contains(point) and annot.info:
                                title = annot.info.get("title", "")
                                if title.startswith("UserNote") or title.startswith("AINote"):
                                    self._adopt_physical_note(annot, page_idx)
                                    return
                except Exception as e:
                    print(f"Ignoring PyMuPDF annot error: {e}")

            super().mousePressEvent(event)

    def _adopt_physical_note(self, annot, page_idx):
        """A note stored inside the PDF file opens the guarded adoption preview (the file is never changed)."""
        from core.services.intelligence.legacy_note_adoption import fingerprint
        from gui.components.dialogs.reference_note_dialog import open_selection_note
        selection = {"source_path": getattr(self, "pdf_path", None),
                     "legacy_annotation": {"page_index": page_idx, "xref": annot.xref, "fingerprint": fingerprint(annot)}}
        open_selection_note(self._app_ctx, selection, (annot.info or {}).get("content") or "", parent=self)

    def mouseMoveEvent(self, event):
        if self._data_select_active and self._data_select_rect_item is not None:
            self._update_data_rect_selection(event)
            event.accept()
        elif self.annot_manager.is_selecting:
            self.annot_manager.update_selection(event)
        else:
            super().mouseMoveEvent(event)
            if self._doc_valid():
                scene_pos = self._event_scene_pos(event)
                self.link_hover.move(scene_pos)
                link = self._get_link_at_scene_pos(scene_pos)
                if self.document_links.hit_at(scene_pos):
                    self.note_hits.clear()
                    self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
                    self.viewport().setToolTip("")
                elif link:
                    self.note_hits.clear()
                    self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
                    link_tip = self._get_link_tooltip(link)
                    self.viewport().setToolTip(link_tip if link_tip else "Link")
                elif self.note_hits.move(scene_pos, event.position().toPoint()):
                    self.viewport().setToolTip("")
                else:
                    self.viewport().unsetCursor()
                    self.viewport().setToolTip(self.annot_manager.selection_tooltip(scene_pos))

    def mouseReleaseEvent(self, event):
        if self._data_select_active and self._data_select_rect_item is not None:
            self._finish_data_rect_selection(event)
            if getattr(self, "data_select_btn", None):
                self.data_select_btn.setChecked(False)
            event.accept()
            return
        if self.annot_manager.is_selecting:
            self.annot_manager.finish_selection(event)
            if getattr(self, "data_select_btn", None) and self.data_select_btn.isChecked() and self.annot_manager.selected_words:
                text = " ".join(w[4] for w in self.annot_manager.selected_words if len(w) > 4)
                self.annot_manager.send_selection_to_data_dock(text)
                self.data_select_btn.setChecked(False)
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        super().mouseReleaseEvent(event)
    def jump_to_source(self, doc_name, quote):
        """
        Receives jump requests from Universal Note Bubbles.
        Leverages the existing search infrastructure to cross-document jump,
        highlight, and perfectly frame the AI's quote.
        """
        if not quote: return

        # 1. Clean the string (LLMs love wrapping citations in quotes)
        clean_quote = quote.strip('"\'').strip()

        # 2. Open the search bar so the user has visual UI feedback
        if not self.search_bar.isVisible():
            self.toggle_search_bar()

        # 3. Inject the quote and force a global search to handle doc switching
        self.search_bar.search_input.setText(clean_quote)
        self.search_bar.scope_combo.setCurrentText("Entire Project")
        self.trigger_search()

        # 4. Anti-Hallucination Fallback: If PyMuPDF chokes on a weird line-break
        # or hyphen, search for the first 6 words to guarantee we still find the context.
        if not self.search_hits:
            words = clean_quote.split()
            if len(words) > 6:
                partial_quote = " ".join(words[:6])
                self.search_bar.search_input.setText(partial_quote)
                self.trigger_search()
    def jump_to_page(self, page_num):
        if 0 <= page_num < len(self.page_rects):
            self._scroll_to_scene_y(self.page_rects[page_num].top())
            QTimer.singleShot(0, self._on_scroll)
            # Scroll event will reposition HUD and trigger buffer update

    def jump_to_annotation(self, page_num, annot_id):
        if page_num >= len(self.page_placeholders):
            self.pending_jump = (page_num, annot_id)
        else:
            self._execute_jump(page_num, annot_id)

    def _jump_to_location(self, page_num, rects=None):
        """Scroll the viewer to a page, optionally framing a specific PDF-coordinate bbox."""
        if page_num is None or not (0 <= page_num < len(self.page_placeholders)):
            return
        if page_num not in getattr(self, "rendered_pages", set()):
            self._render_page_sync(page_num)
        from PySide6.QtWidgets import QApplication
        QApplication.processEvents()
        target = self.page_pixmaps[page_num] if self.page_pixmaps[page_num] else self.page_placeholders[page_num]
        bbox = (rects[0] if rects else None)
        if bbox and len(bbox) >= 4:
            z = self.base_zoom
            qt_rect = QRectF(
                float(bbox[0]) * z, float(bbox[1]) * z,
                (float(bbox[2]) - float(bbox[0])) * z,
                (float(bbox[3]) - float(bbox[1])) * z,
            )
            scene_rect = target.mapToScene(qt_rect).boundingRect()
            self.ensureVisible(scene_rect, 80, 120)
        else:
            self.jump_to_page(page_num)
        if hasattr(self, "page_hud") and self.doc:
            self.page_hud.update_hud(page_num + 1, len(self.doc))
    def _render_page_sync(self, page_num):
        """Synchronously renders a page immediately on the main thread to prevent ghost-jumping."""
        if not self._doc_valid() or not (0 <= page_num < len(self.page_pixmaps)):
            return

        try:
            pixmap = QPixmap.fromImage(self._page_image(page_num))
            self.page_pixmaps[page_num].setPixmap(pixmap)
            self.page_pixmaps[page_num].setVisible(True)
            self.page_pixmaps[page_num].setZValue(1)
            self.page_placeholders[page_num].setVisible(False)

            if hasattr(self, 'rendered_pages'):
                self.rendered_pages.add(page_num)
            if hasattr(self, 'pages_in_flight'):
                self.pages_in_flight.discard(page_num)

            # 🔥 Cleanly render highlights using the new memory manager
            self._draw_standard_highlights(page_num, self.page_pixmaps[page_num])

        except Exception as e:
            print(f"Sync render failed for page {page_num}: {e}")
    def _draw_standard_highlights(self, page_num, page_item):
        """Safely renders permanent highlights while cleaning up old ones to prevent memory leaks."""
        if not self._doc_valid(): return

        if not hasattr(self, 'pdf_highlight_items'):
            self.pdf_highlight_items = {}

        # Clean up old standard highlights for this page to prevent infinite stacking on scroll
        if page_num in self.pdf_highlight_items:
            for old_h in self.pdf_highlight_items[page_num]:
                if old_h.scene():
                    self.scene.removeItem(old_h)
            self.pdf_highlight_items[page_num].clear()
        else:
            self.pdf_highlight_items[page_num] = []

        try:
            page = self.doc.load_page(page_num)
            self.current_links = page.get_links()
            self.page_links[page_num] = self.current_links
            for annot in page.annots():
                if annot.type[0] == 8:  # Highlight
                    for quad in annot.vertices:
                        if hasattr(quad[0], 'x') and hasattr(quad[0], 'y'):
                            xs = [p.x for p in quad]
                            ys = [p.y for p in quad]
                        elif isinstance(quad[0], (float, int)) and len(quad) == 8:
                            xs = [quad[i] for i in range(0, 8, 2)]
                            ys = [quad[i] for i in range(1, 8, 2)]
                        else:
                            continue
                        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
                        z = self.base_zoom
                        qt_rect = QRectF(x0 * z, y0 * z, (x1 - x0) * z, (y1 - y0) * z)
                        h_item = QGraphicsRectItem(qt_rect, page_item)
                        h_item.setBrush(QBrush(QColor(255, 255, 0, 80)))
                        h_item.setPen(QPen(Qt.PenStyle.NoPen))
                        h_item.setZValue(20)
                        self.pdf_highlight_items[page_num].append(h_item)
        except Exception as e:
            print(f"Failed to draw standard highlights: {e}")
        self.project_highlights.draw(page_num, page_item)
        self.document_links.draw(page_num, page_item)
    def _execute_jump(self, page_num, annot_id):
        if 0 <= page_num < len(self.page_placeholders) and self.doc:
            if page_num not in getattr(self, 'rendered_pages', set()):
                self._render_page_sync(page_num)

            from PySide6.QtWidgets import QApplication
            QApplication.processEvents()

            target_item = self.page_pixmaps[page_num] if self.page_pixmaps[page_num] is not None else self.page_placeholders[page_num]
            page = self.doc.load_page(page_num)
            for annot in page.annots():
                if annot.info.get("title") == annot_id:
                    r = annot.rect
                    z = self.base_zoom
                    qt_rect = QRectF(r.x0 * z, r.y0 * z, (r.x1 - r.x0) * z, (r.y1 - r.y0) * z)
                    scene_rect = target_item.mapToScene(qt_rect).boundingRect()

                    # 🔥 FIX: Pan both X and Y axes to perfectly frame the highlight
                    self.ensureVisible(scene_rect, 50, 150)

                    if hasattr(self, 'page_hud'):
                        self.page_hud.update_hud(page_num + 1, len(self.doc))
                    return
            self.jump_to_page(page_num)

    def _execute_search_jump(self, hit):
        page_num = hit['page']
        if 0 <= page_num < len(self.page_pixmaps):
            if page_num not in getattr(self, 'rendered_pages', set()):
                self._render_page_sync(page_num)

            from PySide6.QtWidgets import QApplication
            QApplication.processEvents()

            page_item = self.page_pixmaps[page_num]
            r = hit['rect']
            z = self.base_zoom
            qt_rect = QRectF(r.x0 * z, r.y0 * z, (r.x1 - r.x0) * z, (r.y1 - r.y0) * z)
            scene_rect = page_item.mapToScene(qt_rect).boundingRect()

            # 🔥 FIX: Pan both X and Y axes to perfectly frame the search hit
            self.ensureVisible(scene_rect, 50, 150)

            if hasattr(self, 'page_hud') and self.doc:
                self.page_hud.update_hud(page_num + 1, len(self.doc))

    def _scroll_to_scene_y(self, scene_y):
        scale_y = self.transform().m22()
        if not scale_y:
            scale_y = 1.0
        target_value = int(scene_y * scale_y)
        vbar = self.verticalScrollBar()
        target_value = max(vbar.minimum(), min(target_value, vbar.maximum()))
        vbar.setValue(target_value)

    def zoom_in(self): self.scale(1.1, 1.1)
    def zoom_out(self): self.scale(1 / 1.1, 1 / 1.1)
    def zoom_reset(self):
        if not self.page_placeholders: return
        self.resetTransform()
        view_width = self.viewport().width()
        item = self.page_pixmaps[0] if self.page_pixmaps[0] is not None else self.page_placeholders[0]
        doc_width = item.boundingRect().width()
        if doc_width > 0:
            target_scale = (view_width - 40) / doc_width
            self.scale(target_scale, target_scale)
    # --- NEW METHOD ---
    def sharpen_focus(self):
        """
        Recalculates the core rendering resolution to match the current visual scale.
        This completely eliminates blurriness when zoomed very far out or in!
        """
        if not self.doc: return

        # 1. Calculate how much Qt is currently scaling the image visually
        current_scale = self.transform().m11()

        # If we are already at 100% native scale, there's no blur to fix
        if abs(current_scale - 1.0) < 0.01:
            return

        # 2. Save current scroll position so we don't lose our place
        vbar = self.verticalScrollBar()
        scroll_ratio = vbar.value() / vbar.maximum() if vbar.maximum() > 0 else 0

        # 3. Permanently bake the visual scale into the PDF engine's rendering resolution
        self.base_zoom = self.base_zoom * current_scale

        # 4. Reset Qt's visual scale back to 1.0 (no stretching/squishing)
        self.resetTransform()

        # 5. Force the engine to re-render the document natively at the new resolution
        self.load_document(self.doc)

        # 6. Restore our scroll position (using a tiny delay to let the UI update first)
        QTimer.singleShot(50, lambda: vbar.setValue(int(scroll_ratio * vbar.maximum())))
    def _get_dpi_scale(self):
        try:
            w = self.window()
            return w.devicePixelRatioF() if w else self.devicePixelRatioF()
        except Exception:
            return 1.0

    def _event_scene_pos(self, event):
        # IMPORTANT: Do NOT multiply by devicePixelRatioF here.
        # Qt mouse events are in logical coordinates and mapToScene expects logical viewport coords.
        p = event.position() if hasattr(event, "position") else event.pos()
        return self.mapToScene(p.toPoint() if hasattr(p, "toPoint") else p)

    def _get_link_at_scene_pos(self, scene_pos):
        if not self._doc_valid():
            return None

        page_idx, page_item = self.annot_manager._get_page_at_pos(scene_pos)
        if page_idx == -1 or page_item is None:
            return None

        local_pos = page_item.mapFromScene(scene_pos)
        pdf_x, pdf_y = local_pos.x() / self.base_zoom, local_pos.y() / self.base_zoom
        point = fitz.Point(pdf_x, pdf_y)

        links = self.page_links.get(page_idx)
        if links is None:
            # --- FIX: Safely wrap link extraction so corrupted PDFs don't crash the click! ---
            try:
                page = self.doc.load_page(page_idx)
                links = page.get_links()
            except Exception as e:
                print(f"Ignoring PyMuPDF link error: {e}")
                links = []
            self.page_links[page_idx] = links

        self.current_links = links

        for link in self.current_links:
            link_rect = link.get("from")
            if link_rect and link_rect.contains(point):
                return link
        return None

    def _open_link_target(self, link):
        kind = link.get("kind")

        if kind == fitz.LINK_URI and link.get("uri"):
            webbrowser.open(link["uri"])
            return True

        internal_kinds = {
            getattr(fitz, "LINK_GOTO", -1),
            getattr(fitz, "LINK_GOTOR", -2),
            getattr(fitz, "LINK_NAMED", -3),
        }
        if kind in internal_kinds:
            page = link.get("page")
            if isinstance(page, int) and page >= 0:
                self.jump_to_page(page)
                return True
            resolved_page = self._resolve_internal_link_page(link)
            if isinstance(resolved_page, int) and resolved_page >= 0:
                self.jump_to_page(resolved_page)
                return True

        return False

    def _resolve_internal_link_page(self, link):
        if not self._doc_valid() or not hasattr(self.doc, "resolve_link"):
            return None

        candidates = [link.get("to"), link.get("name"), link.get("uri")]
        for candidate in candidates:
            if not candidate:
                continue
            try:
                resolved = self.doc.resolve_link(candidate)
            except Exception:
                continue

            if isinstance(resolved, int):
                return resolved
            if isinstance(resolved, (tuple, list)) and resolved:
                for value in resolved:
                    if isinstance(value, int):
                        return value
            if isinstance(resolved, dict):
                for key in ("page", "pno", "number"):
                    value = resolved.get(key)
                    if isinstance(value, int):
                        return value

        return None

    def _get_link_tooltip(self, link):
        kind = link.get("kind")
        uri = link.get("uri")

        if kind == fitz.LINK_URI and uri:
            return f"Open: {uri}"

        page = link.get("page")
        if isinstance(page, int) and page >= 0:
            return f"Go to page {page + 1}"

        return "Follow link"

    def copy_to_clipboard(self):
        if not hasattr(self, 'annot_manager') or not self.annot_manager.selected_words:
            return

        selected_text = " ".join(w[4] for w in self.annot_manager.selected_words if len(w) > 4).strip()
        if selected_text:
            QApplication.clipboard().setText(selected_text)
