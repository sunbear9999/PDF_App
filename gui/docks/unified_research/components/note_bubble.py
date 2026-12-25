from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QTextEdit
from PySide6.QtCore import Signal, Qt
from PySide6.QtGui import QCursor
from gui.components.base import BaseCard
from html import escape
from gui.icons import with_icon


class NoteBubbleWidget(BaseCard):
    save_requested = Signal(str, str, str) # quote, note, doc_name
    jump_requested = Signal(str, str)      # doc_name, quote
    source_jump_requested = Signal(dict)
    citation_jump_requested = Signal(dict)
    search_requested = Signal(str)         # quote (for finding similar context)

    def __init__(self, doc_name, quote, note="", theme=None, parent=None, source_meta=None, *, app_context=None):
        super().__init__(theme=theme, accent_color=(theme or {}).get("accent", "#b366ff"), parent=parent)
        self.doc_name = doc_name
        self.quote = quote
        self.current_note = note
        self.source_meta = source_meta or {}

        self.setObjectName("UniversalNoteBubble")

        # Header: Document Name
        number = self.source_meta.get("citation_number")
        prefix = f"[{number}] " if number not in (None, "") else ""
        self.lbl_doc = with_icon(self.add_title(f"<b>{escape(prefix)}{escape(str(doc_name))}</b>"),
                                 "video" if self.source_meta.get("source_type") == "video" else "document")

        # Body: The Exact Quote (Styled as a blockquote)
        self.lbl_quote = self.add_body_text(f"<i>\"{escape(str(quote))}\"</i>", muted=True)
        self.lbl_quote.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        # Editable Note Area
        self.body_layout.addWidget(QLabel("<b>AI Note / Summary:</b>"))
        self.note_edit = QTextEdit()
        self.note_edit.setPlainText(note)
        self.note_edit.setMaximumHeight(60)
        self.body_layout.addWidget(self.note_edit)

        # Action Toolbar
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)

        self.btn_save = QPushButton("Save linked note…")
        self.btn_save.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_save.clicked.connect(lambda: self.save_requested.emit(self.quote, self.note_edit.toPlainText(), self.doc_name))

        self.btn_jump = with_icon(QPushButton("Jump to Source"), "link")
        self.btn_jump.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_jump.clicked.connect(self._emit_jump)

        self.btn_similar = with_icon(QPushButton("Find Similar"), "search")
        self.btn_similar.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_similar.clicked.connect(lambda: self.search_requested.emit(self.quote))

        toolbar.addWidget(self.btn_save)
        toolbar.addWidget(self.btn_jump)
        toolbar.addWidget(self.btn_similar)
        toolbar.addStretch()

        self.body_layout.addLayout(toolbar)
        self.reference_widget = None
        if app_context is not None:
            from gui.components.artifact_reference import ArtifactReferenceWidget
            reference = {**self.source_meta, "quote": quote, "doc_name": doc_name}
            self.reference_widget = ArtifactReferenceWidget(app_context, reference, self)
            self.body_layout.addWidget(self.reference_widget)
            if self.reference_widget.reference.artifact_id:
                self.btn_jump.hide()
        self.update_theme(self.theme)

    def _emit_jump(self):
        if self.reference_widget is not None and self.reference_widget.reference.artifact_id:
            self.reference_widget.jump()
            return
        citation = dict(self.source_meta)
        citation.setdefault("doc_name", self.doc_name)
        citation.setdefault("quote", self.quote)
        self.citation_jump_requested.emit(citation)
        if self.source_meta.get("source_type") == "video":
            self.source_jump_requested.emit(dict(self.source_meta))
        elif not self.property("citation_handler_connected"):
            self.jump_requested.emit(self.doc_name, self.quote)

    def update_theme(self, theme):
        super().update_theme(theme)
        text_color = theme.get('text_main', '#ffffff')
        self.note_edit.setStyleSheet(f"background: transparent; color: {text_color}; border: 1px solid {theme.get('border', '#444')}; border-radius: 4px;")
        btn_style = self.button_style()
        for btn in [self.btn_save, self.btn_jump, self.btn_similar]:
            btn.setStyleSheet(btn_style)
