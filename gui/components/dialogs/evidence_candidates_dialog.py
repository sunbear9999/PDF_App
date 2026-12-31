"""Results of 🔎 Find Evidence: candidate passages for one Claim or Question card.

Each row shows the source and page, the passage, whether it is already on the board,
and actions: 📍 Jump to Source (exact artifact navigation, falling back to the page)
and add buttons that put the passage beside the card as a Quote, optionally linked.
The dialog is a lookup aid: it ranks by relevance only and never says a passage
supports or undercuts the claim; the user decides when adding it.
"""
from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from core.models.ontology_model import EntityType as E
from gui.components.capability_gate import CapabilityGate
from gui.icons import with_icon
from gui.theme.live_style import themed_style

RERANKER_NOTE = {
    "cross-encoder": "Ranked by the cross-encoder reranker.",
    "lexical": "Ranked by word overlap: install the Reranker in AI Setup for better ordering.",
}


class EvidenceCandidatesDialog(QDialog):
    def __init__(self, app_context, finder, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Find Evidence")
        self.setAccessibleName("Find Evidence results")
        self.resize(620, 640)
        self.ctx, self.finder = app_context, finder
        self.target_type, self.items, self.rows = None, [], []
        layout = QVBoxLayout(self)
        self.heading = QLabel("")
        self.heading.setWordWrap(True)
        self.heading.setTextFormat(Qt.TextFormat.RichText)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setProperty("muted", True)
        layout.addWidget(self.heading)
        layout.addWidget(self.summary)
        self.setup_gate = CapabilityGate(app_context, "evidence.find", parent=self, improvements=True)
        layout.addWidget(self.setup_gate.notice)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body = QWidget()
        self.list_layout = QVBoxLayout(self.body)
        self.list_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.list_layout.setSpacing(10)
        scroll.setWidget(self.body)
        layout.addWidget(scroll, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Source location status")
        layout.addWidget(self.status)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        from gui.components.artifact_source_navigator import ArtifactSourceNavigator
        self.navigator = ArtifactSourceNavigator(app_context, self.status.setText, self)

    # -- states -------------------------------------------------------------------
    def start(self, node, query: str) -> None:
        self.target_type = getattr(node, "entity_type", None)
        noun = "Question" if self.target_type == E.QUESTION.value else "Claim"
        short = query if len(query) <= 220 else query[:219] + "…"
        self.heading.setText(f"<b>{noun}:</b> “{escape(short)}”")
        self.summary.setText("Searching the project index…")
        self.status.clear()
        self._clear()

    def show_error(self, text: str) -> None:
        self.summary.setText(text)

    def show_results(self, result: dict) -> None:
        self._clear()
        self.items = list(result.get("items") or [])
        note = RERANKER_NOTE.get(result.get("reranker"), "")
        if not self.items:
            self.summary.setText("No passages found. Check that your sources are indexed "
                                 "(Intelligence dock), or reword the card. " + note)
            return
        sources = len({item.get("source_id") or item.get("source_title") for item in self.items})
        self.summary.setText(f"{len(self.items)} candidate passages from {sources} source(s). {note} "
                             "Read each one: relevance is not agreement.")
        for item in self.items:
            row = self._row(item)
            self.rows.append(row)
            self.list_layout.addWidget(row)

    def _clear(self) -> None:
        self.items, self.rows = [], []
        while self.list_layout.count():
            widget = self.list_layout.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()

    # -- rows ---------------------------------------------------------------------
    def _row(self, item: dict) -> QFrame:
        frame = QFrame(self.body)
        frame.setObjectName("evidenceCandidate")
        themed_style(frame, lambda t: f"#evidenceCandidate {{ border: 1px solid {t['border']}; border-radius: 6px; }}")
        box = QVBoxLayout(frame)
        where = escape(item.get("source_title") or "Unknown source")
        if item.get("page") is not None:
            where += f" · p. {item['page'] + 1}"
        elif item.get("timestamp") is not None:
            seconds = int(item["timestamp"])
            where += f" · {seconds // 60}:{seconds % 60:02d}"
        header = with_icon(QLabel(f"<b>{where}</b>" + ("  <i>(already on the board)</i>" if item.get("on_board") else "")), "document")
        header.setTextFormat(Qt.TextFormat.RichText)
        header.setToolTip(f"Score {item.get('score')}: {', '.join(item.get('signals') or [])}\n{item.get('reason', '')}")
        box.addWidget(header)
        text = QLabel(f"“{escape(item.get('text', ''))}”")
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        box.addWidget(text)
        actions = QHBoxLayout()
        jump = with_icon(QPushButton("Jump to Source", frame), "location")
        jump.clicked.connect(lambda _=False, i=item: self.jump(i))
        actions.addWidget(jump)
        actions.addStretch()
        from gui.workspace.evidence_finder import LINKS
        for label, relation in LINKS.get(self.target_type, ()):
            button = with_icon(QPushButton(f"{label}", frame), "add")
            button.setToolTip(f"Add as a Quote beside the card, connected with “{label}”.")
            button.clicked.connect(lambda _=False, i=item, r=relation: self.add(i, r))
            actions.addWidget(button)
        plain = with_icon(QPushButton("Add", frame), "add")
        plain.setToolTip("Add as a Quote beside the card without a connection.")
        plain.clicked.connect(lambda _=False, i=item: self.add(i, None))
        actions.addWidget(plain)
        box.addLayout(actions)
        frame.item, frame.header = item, header
        return frame

    def jump(self, item: dict) -> bool:
        if item.get("artifact_id") and self.navigator.navigate(item["artifact_id"]):
            return True
        from gui.workspace.source_jump import open_location
        location = {"path": item.get("source_path"), "source_id": item.get("source_id"),
                    "page": item.get("page"), "timestamp": item.get("timestamp")}
        if location["path"] or location["source_id"]:
            open_location(self.ctx, location)
            return True
        self.status.setText("This passage has no recorded source location.")
        return False

    def add(self, item: dict, relation):
        node = self.finder.add(item, relation)
        if node is not None:
            for row in self.rows:
                if row.item is item:
                    row.header.setText(row.header.text().replace("  <i>(already on the board)</i>", "")
                                       + "  <i>(already on the board)</i>")
            self.status.setText("Added to the board beside the card." + (" Connected." if relation else ""))
        return node
