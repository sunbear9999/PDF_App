# gui/components/annotation_manager.py
from PySide6.QtWidgets import QGraphicsRectItem, QInputDialog, QWidget, QMenu, QVBoxLayout, QTextEdit, QPushButton
from PySide6.QtGui import QColor, QBrush, QPen, QAction, QTextCursor, QDesktopServices
from PySide6.QtCore import Qt, QRectF, QObject, Signal, QThread, QUrl
import shiboken6
import re
from core.events.event_bus import EventBus
from core.events.domains.document_events import DocumentIntent, DocumentPayload
from core.events.domains.tool_events import DictionaryIntent, DictionaryPayload
from gui.components.capability_gate import blueprint_state, gate_menu_action
from gui.icons import with_icon, with_spec

class AnnotationManager(QObject):
    note_added = Signal()
    highlight_created = Signal(object, object)

    def __init__(self, viewer, app_context=None):
        super().__init__()
        self.viewer = viewer
        self._ctx = app_context
        self.bus = EventBus.get_instance()
        self.is_selecting = False
        self.start_word_idx = None
        self.current_page_idx = -1
        self.page_words = []
        self.temp_highlights = []
        self.selected_words = []
        from gui.components.selection_entity_actions import SelectionEntityActions
        self.entity_actions = SelectionEntityActions(
            app_context, viewer, self.selected_text,
            lambda: getattr(viewer, "current_pdf_path", "") or getattr(viewer, "pdf_path", "") or "",
            lambda: self.current_page_idx if self.current_page_idx >= 0 else None)

    def selected_text(self) -> str:
        return " ".join(w[4] for w in self.selected_words) if self.selected_words else ""

    def selection_tooltip(self, scene_pos) -> str:
        """Whether the hovered selection is a saved entity ("" outside it or before the lookup answers)."""
        return self.entity_actions.tooltip() if self.selected_words and self.is_pos_in_selection(scene_pos) else ""

    def toggle_search(self):
        if hasattr(self.viewer, 'toggle_search_bar'):
            self.viewer.toggle_search_bar()

    def _get_page_at_pos(self, scene_pos):
        # Use pixmap if present, else placeholder
        items = []
        if hasattr(self.viewer, 'page_pixmaps') and hasattr(self.viewer, 'page_placeholders'):
            for pix, placeholder in zip(self.viewer.page_pixmaps, self.viewer.page_placeholders):
                items.append(pix if pix is not None else placeholder)
        else:
            return -1, None
        for i, item in enumerate(items):
            try:
                if item is not None and shiboken6.isValid(item) and item.sceneBoundingRect().contains(scene_pos):
                    return i, item
            except RuntimeError:
                continue
        return -1, None

    def _get_word_at_pos(self, local_pos, zoom):
        if not self.page_words: return None

        pdf_x, pdf_y = local_pos.x() / zoom, local_pos.y() / zoom
        best_idx = None
        best_dist = float('inf')

        for i, w in enumerate(self.page_words):
            x0, y0, x1, y1 = w[:4]
            if x0 <= pdf_x <= x1 and y0 <= pdf_y <= y1:
                return i

            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            dist = (pdf_x - cx)**2 + ((pdf_y - cy) * 4)**2
            if dist < best_dist:
                best_dist = dist
                best_idx = i

        return best_idx if best_dist < 5000 else None

    def clear_selection(self):
        for h in self.temp_highlights:
            try:
                if h.scene():
                    self.viewer.scene.removeItem(h)
            except RuntimeError:
                pass # The C++ object was already deleted, safe to ignore
        self.temp_highlights.clear()
        self.selected_words.clear()
        self.start_word_idx = None

    def has_selection(self):
        return len(self.selected_words) > 0

    def is_pos_in_selection(self, scene_pos):
        if not self.temp_highlights: return False
        for h in self.temp_highlights:
            try:
                if h.sceneBoundingRect().contains(scene_pos):
                    return True
            except RuntimeError:
                pass
        return False

    def _event_scene_pos(self, event):
        if hasattr(self.viewer, "_event_scene_pos"):
            return self.viewer._event_scene_pos(event)
        return self.viewer.mapToScene(event.pos())

    def start_selection(self, event):
        self.start_selection_at(self._event_scene_pos(event))

    def start_selection_at(self, scene_pos):
        self.clear_selection()
        self.current_page_idx, self.active_page_item = self._get_page_at_pos(scene_pos)

        if self.current_page_idx != -1 and self.viewer.doc and self.active_page_item is not None:
            self.is_selecting = True
            page = self.viewer.doc.load_page(self.current_page_idx)

            words = page.get_text("words")
            words.sort(key=lambda w: (w[5], w[6], w[7]))
            self.page_words = words

            local_pos = self.active_page_item.mapFromScene(scene_pos)
            self.start_word_idx = self._get_word_at_pos(local_pos, self.viewer.base_zoom)

    def update_selection(self, event):
        if self.is_selecting and self.start_word_idx is not None and self.active_page_item is not None:
            scene_pos = self._event_scene_pos(event)
            local_pos = self.active_page_item.mapFromScene(scene_pos)
            end_word_idx = self._get_word_at_pos(local_pos, self.viewer.base_zoom)

            if end_word_idx is not None:
                self._draw_temp_selection(self.start_word_idx, end_word_idx)

    def _draw_temp_selection(self, start_idx, end_idx):
        # Remove old temp highlights
        for h in self.temp_highlights:
            try:
                if h.scene():
                    self.viewer.scene.removeItem(h)
            except RuntimeError:
                pass
        self.temp_highlights.clear()

        lo, hi = sorted([start_idx, end_idx])
        zoom = self.viewer.base_zoom

        for w in self.page_words[lo:hi+1]:
            qt_rect = QRectF(w[0] * zoom, w[1] * zoom, (w[2]-w[0]) * zoom, (w[3]-w[1]) * zoom)
            scene_rect = self.active_page_item.mapToScene(qt_rect).boundingRect()
            h_item = QGraphicsRectItem(scene_rect)
            # Use a more visible blue highlight for selection
            h_item.setBrush(QBrush(QColor(51, 153, 255, 120)))
            h_item.setPen(QPen(Qt.PenStyle.NoPen))
            h_item.setZValue(1000)  # Ensure highlight is above the page
            self.viewer.scene.addItem(h_item)
            self.temp_highlights.append(h_item)

    def finish_selection(self, event):
        if not self.is_selecting:
            return
        self.is_selecting = False

        if self.start_word_idx is not None and self.temp_highlights and self.active_page_item is not None:
            scene_pos = self._event_scene_pos(event)
            local_pos = self.active_page_item.mapFromScene(scene_pos)
            end_word_idx = self._get_word_at_pos(local_pos, self.viewer.base_zoom)

            if end_word_idx is not None:
                lo, hi = sorted([self.start_word_idx, end_word_idx])
                self.selected_words = self.page_words[lo:hi+1]

                if self.selected_words:
                    self.entity_actions.lookup()
                # Notify plugins that subscribed via api.on_text_selected()
                if self.selected_words:
                    try:
                        from core.events.domains.document_events import DocumentPayload
                        text = " ".join(w[4] for w in self.selected_words)
                        doc_path = getattr(self.viewer, "current_pdf_path", "") or getattr(self.viewer, "pdf_path", "") or ""
                        payload = DocumentPayload(
                            path=doc_path,
                            text=text,
                            context={
                                "page_num": self.current_page_idx,
                                "doc_path": doc_path,
                                "pdf_path": doc_path,
                                "rects": [list(w[:4]) for w in self.selected_words],
                                "words": [list(w[:5]) for w in self.selected_words],
                            },
                        )
                        self.bus.document_text_selected.emit(None, payload)
                    except Exception:
                        pass

    def show_context_menu(self, global_pos):
        menu = QMenu(self.viewer)
        menu.setStyleSheet("""
            QMenu { background-color: #2b2b2b; color: white; border: 1px solid #444; font-weight: bold; }
            QMenu::item:selected { background-color: #0078D7; }
        """)

        # We need the extracted text right away so we can scan it for URLs
        extracted_text = " ".join(w[4] for w in self.selected_words) if self.selected_words else ""

        colors = [
            ("Yellow", (1.0, 0.9, 0.0)),
            ("Green", (0.0, 0.8, 0.4)),
            ("Blue", (0.2, 0.6, 1.0)),
            ("Purple", (0.7, 0.4, 1.0)),
            ("Red", (1.0, 0.3, 0.3))
        ]

        hl_menu = with_icon(menu.addMenu("Highlight..."), "highlight")
        for name, rgb in colors:
            action = QAction(f"{name}", self.viewer)
            action.triggered.connect(lambda checked, c=rgb: self.apply_highlight(c))
            hl_menu.addAction(action)

        # Regex URL Extractor
        if extracted_text:
            urls = []

            # Method 1: Standard extraction (works for intact URLs inside larger paragraphs)
            standard_urls = re.findall(r'(https?://[^\s]+)', extracted_text)
            urls.extend(standard_urls)

            # Method 2: Aggressive compression for broken links
            # If the user highlighted a link split across lines, it will have spaces inside it.
            # Stripping all whitespace reconstructs the broken URL.
            compressed_text = re.sub(r'\s+', '', extracted_text)

            if compressed_text.startswith(('http://', 'https://', 'www.')):
                formatted_url = 'https://' + compressed_text if compressed_text.startswith('www.') else compressed_text
                if formatted_url not in urls:
                    urls.append(formatted_url)

            # Deduplicate just in case
            urls = list(set(urls))

            if urls:
                menu.addSeparator()
                for url in urls:
                    # Strip trailing punctuation
                    clean_url = url.rstrip('.,;:"\'()')

                    # Shorten visually so it doesn't stretch the menu across the screen
                    display_url = clean_url[:40] + "..." if len(clean_url) > 40 else clean_url
                    url_action = with_icon(menu.addAction(f"Open: {display_url}"), "globe")

                    # Use a default argument in the lambda to bind the loop variable safely
                    url_action.triggered.connect(lambda checked, u=clean_url: QDesktopServices.openUrl(QUrl(u)))

        menu.addSeparator()

        ai_action = with_icon(menu.addAction("Ask AI About Selection"), "ai")
        ai_action.triggered.connect(self.ask_ai_about_selection)
        gate_menu_action(menu, self._ctx, "ai.chat", ai_action)

        reword_action = with_icon(menu.addAction("Reword this"), "write")
        reword_action.triggered.connect(self.reword_selection)
        gate_menu_action(menu, self._ctx, self._needs("reword"), reword_action)

        define_action = with_icon(menu.addAction("Define"), "book")
        define_action.triggered.connect(self.define_selection)
        similar_action = with_icon(menu.addAction("Find Similar Context"), "link")
        similar_action.triggered.connect(lambda: self.trigger_similar_context(extracted_text))
        gate_menu_action(menu, self._ctx, self._needs("similar"), similar_action)
        opposing_action = with_icon(menu.addAction("Find Opposing Views"), "balance")
        opposing_action.triggered.connect(lambda: self.trigger_opposing_views(extracted_text))
        gate_menu_action(menu, self._ctx, self._needs("opposing"), opposing_action)
        cite_action = with_icon(menu.addAction("Copy In-Text Citation"), "clipboard")
        cite_action.triggered.connect(self.copy_in_text_citation)

        data_action = with_icon(menu.addAction("Send to Data Dock"), "data")
        data_action.triggered.connect(lambda: self.send_selection_to_data_dock(extracted_text))
        self.entity_actions.add_to_menu(menu)

        self._inject_plugin_items(menu, extracted_text)
        self._inject_dock_actions(menu, extracted_text)
        menu.exec(global_pos)

    def send_selection_to_data_dock(self, selected_text: str):
        from core.events.domains.data_dock_events import DataDockIntent, DataDockPayload
        doc_path = getattr(self.viewer, "current_pdf_path", "") or getattr(self.viewer, "pdf_path", "") or ""
        payload = DocumentPayload(
            path=doc_path,
            text=selected_text,
            context={
                "page_num": self.current_page_idx,
                "doc_path": doc_path,
                "pdf_path": doc_path,
                "rects": [list(w[:4]) for w in self.selected_words],
                "words": [list(w[:5]) for w in self.selected_words],
            },
        )
        self.bus.pdf_data_selection_ready.emit(None, payload)
        if self._ctx and self._ctx.dock_manager:
            self._ctx.dock_manager.spawn("data_dock")
        self.bus.data_dock_action_requested.emit(
            DataDockIntent.LOAD_SELECTION,
            DataDockPayload(selection=payload),
        )
        self.clear_selection()

    def _inject_plugin_items(self, menu, selected_text: str = "") -> None:
        """Append plugin-registered PDF context menu actions to an existing menu."""
        action_registry = self._ctx.action_registry if self._ctx else None
        if not action_registry:
            return
        from gui.registry.context_menu_registry import ContextMenuContext
        ctx = ContextMenuContext(
            context_type="pdf:text_selection",
            selected_ids=[],
            payload={"text": selected_text},
            event_bus=self._ctx.bus if self._ctx else None,
        )
        specs = list(action_registry.iter_mount("context_menu:pdf:text_selection"))
        if not specs:
            return
        menu.addSeparator()
        for spec in specs:
            if spec.separator_before:
                menu.addSeparator()
            action = with_spec(menu.addAction(""), spec)
            if spec.tooltip:
                action.setToolTip(spec.tooltip)
            if spec.callback:
                action.triggered.connect(lambda checked=False, cb=spec.callback, c=ctx: cb(c))

    def _inject_dock_actions(self, menu, selected_text: str = "") -> None:
        """Append DockActionSpec-registered actions for the SOURCE_VIEWER_TEXT_SELECTION mount."""
        from core.engine.dock_mounts import SOURCE_VIEWER_TEXT_SELECTION
        from gui.components.dock_action_mixin import inject_dock_actions_into_menu
        inject_dock_actions_into_menu(
            menu,
            SOURCE_VIEWER_TEXT_SELECTION,
            dock_id="source_viewer",
            zone="context_menu:text_selection",
            app_context=self._ctx,
            selection=selected_text,
            source_path=getattr(self.viewer, "pdf_path", None) or getattr(self.viewer, "current_pdf_path", None),
        )

    def copy_in_text_citation(self):
        current_doc = getattr(self.viewer, "pdf_path", None)
        if current_doc and self.current_page_idx >= 0 and self._ctx:
            cm = self._ctx.citation_manager
            citation_text = cm.format_in_text(current_doc, self.current_page_idx)
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(citation_text)
            self._ctx.bus.status_message_requested.emit(f"Copied citation: {citation_text}", 3000)
        self.clear_selection()

    def reword_selection(self):
        if not self.selected_words: return
        extracted_text = " ".join(w[4] for w in self.selected_words)
        self._dispatch_ai_blueprint("reword", extracted_text)
        self.clear_selection()

    def trigger_similar_context(self, selected_text):
        if not selected_text.strip(): return
        self._dispatch_ai_blueprint("similar", selected_text)
        self.clear_selection()

    def trigger_opposing_views(self, selected_text):
        if not selected_text.strip(): return
        self._dispatch_ai_blueprint("opposing", selected_text)
        self.clear_selection()

    def _needs(self, action_type: str):
        """What this menu entry needs, asked when the menu is drawn."""
        return lambda: blueprint_state(self._ctx, self._selection_blueprint(action_type, ""), "This AI tool")

    def _selection_blueprint(self, action_type: str, text: str):
        from core.engine.default_blueprints import DefaultBlueprints
        allowed_docs = []
        if self._ctx and self._ctx.project_manager:
            from gui.utils.document_helpers import active_pdf_paths
            allowed_docs = active_pdf_paths(self._ctx.project_manager)

        if action_type == "reword":
            return DefaultBlueprints.get_reword_blueprint(text)
        if action_type == "similar":
            return DefaultBlueprints.get_similar_context_blueprint(text, allowed_docs)
        if action_type == "opposing":
            return DefaultBlueprints.get_opposing_views_blueprint(text, allowed_docs)
        return None

    def _dispatch_ai_blueprint(self, action_type: str, text: str):
        """Universal dispatcher that routes context menu actions through workflow events."""
        from core.events.domains.workflow_events import WorkflowIntent, WorkflowPayload
        blueprint = self._selection_blueprint(action_type, text)
        if blueprint is None:
            return
        active_model = self._ctx.get_active_ai_model() if self._ctx else ""

        self.bus.workflow_action_requested.emit(
            WorkflowIntent.RUN_BLUEPRINT,
            WorkflowPayload(
                blueprint=blueprint,
                initial_state={"selected_model": active_model},
                job_name=blueprint.name,
            ),
        )

    def define_selection(self):
        if not self.selected_words: return
        extracted_text = " ".join(w[4] for w in self.selected_words).strip()

        # Clean up punctuation attached to the highlighted word
        import string
        extracted_text = extracted_text.strip(string.punctuation)

        # Limit the dictionary lookup to a maximum of 3-4 words
        # so users don't accidentally try to "define" a whole paragraph
        words = extracted_text.split()
        if len(words) > 4:
            extracted_text = " ".join(words[:4])

        # Force the Dictionary Dock to spawn or revive
        if self._ctx and self._ctx.dock_manager:
            self._ctx.dock_manager.spawn("dicts")

        # Push the text into the dictionary service.
        self.bus.dictionary_action_requested.emit(DictionaryIntent.PUBLIC_SEARCH, DictionaryPayload(query=extracted_text))

        self.clear_selection()

    def apply_highlight(self, color_tuple):
        if not self.selected_words:
            return

        extracted_text = " ".join(w[4] for w in self.selected_words)
        from gui.components.note_popover import open_note_popover
        selection = {"source_path": getattr(self.viewer, "pdf_path", None),
                     "page_index": self.current_page_idx, "quote": extracted_text,
                     "rects": [list(word[:4]) for word in self.selected_words],
                     "color": QColor.fromRgbF(*color_tuple[:3]).name()}
        pixmaps = getattr(self.viewer, "page_pixmaps", [])
        page_item = pixmaps[self.current_page_idx] if 0 <= self.current_page_idx < len(pixmaps) else None
        hits = getattr(self.viewer, "note_hits", None)
        anchor = hits.anchor_for(selection, page_item) if hits is not None and page_item is not None else None
        # The highlight is saved at once; the small box below it takes an optional note.
        popover = open_note_popover(self._ctx, self.viewer.viewport(), selection=selection, anchor=anchor)
        self.clear_selection()
        if popover is None:
            self.bus.status_message_requested.emit("Open a project with linked-note support before saving a highlight.", 5000)

    def ask_ai_about_selection(self):
        if not self.selected_words: return
        extracted_text = " ".join(w[4] for w in self.selected_words)

        # Force the AI/research dock to spawn or revive.
        if self._ctx and self._ctx.dock_manager:
            try:
                self._ctx.dock_manager.spawn("research")
            except Exception:
                pass

        # Push the extracted text into the input field
        research_docks = self._ctx.dock_manager.get_inner_widgets("research") if (self._ctx and self._ctx.dock_manager) else []
        for dock in research_docks:
            if hasattr(dock, "chat_input"):
                dock.chat_input.setText(f"Explain this text: \"{extracted_text}\"")
                dock.chat_input.setFocus()
                break

        self.clear_selection()
