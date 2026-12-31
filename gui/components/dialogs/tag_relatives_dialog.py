import os
from html import escape
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QWidget, QFrame, QMessageBox, QSizePolicy)
from PySide6.QtCore import Qt
from core.events.event_bus import EventBus
from core.events.domains.document_events import DocumentIntent, DocumentPayload
from gui.utils.document_helpers import active_pdf_paths
from gui.icons import with_icon
from gui.theme.live_style import themed_style


def _page(match):
    """Counted from 0; None for a source without pages. Search results keep it in their locator."""
    page = match.get("page")
    page = (match.get("source_locator") or {}).get("page") if page is None else page
    return page if isinstance(page, int) else None


def _place(match) -> str:
    return "" if _page(match) is None else f"(Page {_page(match) + 1})"


class AIResultsDialog(QDialog):
    def __init__(self, window_title, matches, app_context, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._ctx = app_context
        self.matches = matches
        self.bus = EventBus.get_instance()
        self.setWindowTitle(window_title)
        self.resize(650, 600)

        layout = QVBoxLayout(self)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { border: none; }")

        content_widget = QWidget()
        self.content_layout = QVBoxLayout(content_widget)
        self.content_layout.setSpacing(15)

        tm = getattr(app_context, 'theme_manager', None) if app_context else None
        theme_dict = tm.get_theme() if tm else {'bg_panel': '#2b2b2b', 'border': '#444', 'text_main': '#fff', 'accent': '#0078D7'}

        for match in matches:
            self._build_bubble(match, theme_dict)
        if not matches:
            self.content_layout.addWidget(QLabel("No passages found."))

        self.content_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(content_widget)
        layout.addWidget(scroll)

        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        themed_style(btn_close, lambda t: f"background-color: {t.get('bg_panel')}; padding: 8px; border-radius: 4px; color: {t.get('text_main')};", theme_dict)
        layout.addWidget(btn_close)

    def _build_bubble(self, match, theme):
        bubble = QFrame()
        themed_style(bubble, lambda t: f"""
            QFrame {{
                background-color: {t.get('bg_panel', '#2b2b2b')};
                border: 1px solid {t.get('border', '#444')};
                border-radius: 8px;
                padding: 10px;
            }}
        """, theme)
        b_layout = QVBoxLayout(bubble)

        header = with_icon(QLabel(f"<b>{escape(str(match['doc_name']))}</b> {_place(match)}"), "document")
        header.setStyleSheet("border: none; background: transparent;")
        b_layout.addWidget(header)

        text_lbl = QLabel(f"<i>\"{escape(str(match['text']))}\"</i>")
        text_lbl.setWordWrap(True)
        text_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum) 
        text_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        themed_style(text_lbl, lambda t: (
            f"border: none; background: transparent; color: {t.get('text_main', '#ccc')}; margin-top: 5px; margin-bottom: 10px;"), theme)
        b_layout.addWidget(text_lbl)

        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        btn_jump = with_icon(QPushButton("Jump to Page"), "link")
        btn_jump.setCursor(Qt.CursorShape.PointingHandCursor)
        themed_style(btn_jump, lambda t: (
            f"background-color: {t.get('bg_input', '#444')}; color: {t.get('text_main', '#fff')}; "
            f"border: 1px solid {t.get('border', '#444')}; padding: 6px 12px; border-radius: 4px;"), theme)
        btn_jump.clicked.connect(lambda _, m=match: self._jump_to_match(m))

        btn_save = QPushButton("Save linked note…")
        btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        themed_style(btn_save, lambda t: f"background-color: {t.get('accent', '#0078D7')}; color: white; border: none; padding: 6px 12px; border-radius: 4px;", theme)
        btn_save.clicked.connect(lambda _, m=match: self._save_as_note(m))

        btn_layout.addWidget(btn_jump)
        btn_layout.addWidget(btn_save)
        b_layout.addLayout(btn_layout)
        if match.get("artifact_id"):
            from gui.components.artifact_reference import ArtifactReferenceWidget
            reference = ArtifactReferenceWidget(self._ctx, match, bubble)
            b_layout.addWidget(reference)
            btn_jump.hide()

        self.content_layout.addWidget(bubble)

    def _jump_to_match(self, match):
        if match.get("artifact_id"):
            return  # Artifact-backed controls above own exact navigation.
        pm = getattr(self._ctx, 'project_manager', None) if self._ctx else None
        pdf_path = next((p for p in active_pdf_paths(pm) if os.path.basename(p) == match['doc_name']), None) if pm else None
        if not pdf_path:
            QMessageBox.warning(self, "Error", "Document not found in project.")
            return

        self.bus.document_action_requested.emit(
            DocumentIntent.JUMP_TO_LOCATION, DocumentPayload(path=pdf_path, page_num=_page(match)))

    def _save_as_note(self, match):
        from gui.components.dialogs.reference_note_dialog import open_reference_note
        open_reference_note(self._ctx, {**match, "quote": match.get("text", "")},
                            origin={"kind": "retrieval"}, parent=self)
