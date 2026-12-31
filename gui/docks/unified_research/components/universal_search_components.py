from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QApplication
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCursor
from gui.components.base import BaseCard, BaseSearchBar
from gui.components.flow_layout import FlowLayout
from html import escape
from gui.components.external_search import engine_button
from gui.icons import with_icon


class UniversalSearchBar(BaseSearchBar):
    """A highly reusable search bar that can accept custom action buttons."""

    def __init__(self, title="Quick Search:", placeholder="Type query...", buttons=None, theme=None, parent=None):
        super().__init__(title=title, placeholder=placeholder, buttons=buttons, theme=theme, parent=parent)
        for button, (label, engine_id) in zip(self.action_buttons, self.buttons_config):
            engine_button(button, label, engine_id)


class ReusableCitationCard(BaseCard):
    action_requested = Signal(str, dict) # e.g. "jump", {"doc_name": "...", "text": "..."}

    def __init__(self, doc_name, text, score=None, metadata=None, theme=None, parent=None, *, app_context=None):
        super().__init__(theme=theme, accent_color=(theme or {}).get("success", "#00cc66"), parent=parent)
        self.doc_name = doc_name
        self.text = text
        self.metadata = metadata or {}

        score_str = f" (Relevance {float(score):.3f})" if score is not None else ""
        with_icon(self.add_title(f"<b>{escape(str(doc_name))}</b>{score_str}"), "document")
        self.lbl_text = self.add_body_text(f"<i>\"{escape(str(text))}\"</i>", muted=True)
        self.setToolTip("Retrieval relevance is a ranking score, not a calibrated probability.")

        self.btn_jump = with_icon(self.add_action_button("Jump to Document", "jump",
                                                         {"doc_name": self.doc_name, "text": self.text}), "link")
        self.btn_jump.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.reference_widget = None
        if app_context is not None:
            from gui.components.artifact_reference import ArtifactReferenceWidget
            self.reference_widget = ArtifactReferenceWidget(app_context,
                {**self.metadata, "quote": text, "doc_name": doc_name}, self, allow_note=True,
                note_origin={"kind": "retrieval"})
            self.body_layout.addWidget(self.reference_widget)
            if self.reference_widget.reference.artifact_id:
                self.btn_jump.hide()


class ReusableTermCard(BaseCard):
    action_requested = Signal(str, dict)  # e.g. "search_external", {"engine": "jstor", "term": "..."}

    def __init__(self, term, description, buttons_config=None, theme=None, parent=None, angle: str = "",
                 todo_button: bool = True):
        super().__init__(theme=theme, parent=parent)
        self.term = term
        self.description = str(description or "")
        self.angle = (angle or "").strip()
        self.buttons_config = buttons_config or []

        self.body_layout.setContentsMargins(10, 8, 10, 8)
        self.body_layout.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(6)
        self.lbl_term = QLabel(f"<b>{escape(str(term))}</b>", self)
        self.lbl_term.setWordWrap(True)
        self.lbl_term.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_term.setStyleSheet("font-size: 13px; background: transparent;")
        header.addWidget(self.lbl_term, 1)

        self.lbl_angle = None
        if self.angle:
            self.lbl_angle = QLabel(escape(self.angle), self)
            self.lbl_angle.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_angle.setStyleSheet(self._angle_badge_style())
            header.addWidget(self.lbl_angle, 0, Qt.AlignmentFlag.AlignTop)

        self.body_layout.addLayout(header)
        self.lbl_desc = self.add_body_text(escape(str(description)) if description else "", muted=True)
        if not description:
            self.lbl_desc.setVisible(False)
        else:
            self.lbl_desc.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.action_buttons = []
        btn_layout = FlowLayout()
        for label, engine_id in self.buttons_config:
            btn = engine_button(QPushButton(self), label, engine_id)
            btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn.clicked.connect(
                lambda checked=False, e=engine_id: self.action_requested.emit(
                    "search_external", {"engine": e, "term": self.term}
                )
            )
            btn_layout.addWidget(btn)
            self.action_buttons.append(btn)

        self.btn_copy = QPushButton("Copy", self)
        self.btn_copy.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_copy.setToolTip("Copy this search query to the clipboard")
        self.btn_copy.clicked.connect(self._copy_term)
        btn_layout.addWidget(self.btn_copy)
        self.action_buttons.append(self.btn_copy)
        self.btn_todo = None
        if todo_button:
            self.btn_todo = with_icon(QPushButton("To-do", self), "todo")
            self.btn_todo.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            self.btn_todo.setToolTip("Save this search card to your To-do list under Searches to try, buttons and all."
                                     "\nShift+click to choose the list or group and add a note.")
            self.btn_todo.clicked.connect(self._add_todo)
            btn_layout.addWidget(self.btn_todo)
            self.action_buttons.append(self.btn_todo)
        self.body_layout.addLayout(btn_layout)
        self.update_theme(theme)

    def _add_todo(self) -> None:
        shift = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        self.action_requested.emit("add_todo", {"term": self.term, "description": self.description,
                                                "angle": self.angle, "interactive": shift})

    def _copy_term(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self.term)

    def _angle_badge_style(self) -> str:
        pal = self.palette()
        bg = pal.color(pal.ColorRole.AlternateBase).name()
        border = pal.color(pal.ColorRole.Highlight).name()
        fg = pal.color(pal.ColorRole.Text).name()
        return (
            f"font-size: 11px; padding: 2px 8px; border-radius: 10px; "
            f"background-color: {bg}; border: 1px solid {border}; color: {fg};"
        )

    def update_theme(self, theme):
        super().update_theme(theme)
        if getattr(self, "lbl_angle", None) is not None:
            self.lbl_angle.setStyleSheet(self._angle_badge_style())
        if hasattr(self, "action_buttons"):
            btn_style = self.button_style()
            for btn in self.action_buttons:
                btn.setStyleSheet(btn_style)
