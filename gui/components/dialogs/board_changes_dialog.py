"""Review window for suggested board changes: tick what to add, change the wording, then add it.

Three lists: new cards (type, text and note can be changed; a quote's wording is the source's own and stays as
it is), changes to cards already on the board (before and after), and connections. A connection follows its cards:
it cannot be added while one of its new cards is not ticked.
"""
from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from core.models.ontology_model import EntityType as E
from core.services.intelligence.context_sources import page_text
from core.services.knowledge.board_type_guide import card_types, model_fields
from gui.icons import with_icon

NOTICE = ("Written by a local language model from the answer in the chat. It can be wrong: read each item before adding it.")
LINE_CHARS = 85             # about one line of the window at its normal width


def _label(html: str, small: bool = False) -> QLabel:
    label = QLabel(html)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if small:
        label.setStyleSheet("font-size: 11px;")
    return label


class BoardChangesDialog(QDialog):
    def __init__(self, changes, proposal, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Suggested board changes")
        self.resize(720, 700)
        self.changes, self.proposal = changes, proposal
        self.card_rows, self.edit_rows, self.link_rows = [], [], []
        layout = QVBoxLayout(self)
        notice = with_icon(QLabel(NOTICE), "ai")
        notice.setWordWrap(True)
        notice.setAccessibleName("Generative AI notice")
        notice.setStyleSheet("color: #b58900;")
        layout.addWidget(notice)
        self.box = self._scroll(layout)
        if proposal.get("plan"):
            self.box.addWidget(_label("<b>Plan</b><br>" + "<br>".join(f"• {escape(line)}" for line in proposal["plan"])))
        self._section("New cards", proposal["cards"], self._card_row)
        self._section("Changes to your cards", proposal["edits"], self._edit_row)
        self._section("Connections", proposal["links"], self._link_row)
        self._buttons(layout)
        self.refresh()

    def _scroll(self, layout):
        scroll, inner = QScrollArea(), QWidget()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        box = QVBoxLayout(inner)
        box.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(inner)
        layout.addWidget(scroll, 1)
        return box

    def _buttons(self, layout):
        row = QHBoxLayout()
        self.all_button = QPushButton("Untick all")
        self.all_button.clicked.connect(self.toggle_all)
        self.add_button = with_icon(QPushButton("Add to board"), "add")
        self.add_button.setToolTip("Apply the ticked items as one step. Undo on the board takes them back; "
                                   "highlights made for new quotes stay in Notes.")
        self.add_button.clicked.connect(self.apply)
        dismiss = QPushButton("Close without adding")
        dismiss.clicked.connect(self.close)
        row.addWidget(self.all_button)
        row.addStretch()
        row.addWidget(self.add_button)
        row.addWidget(dismiss)
        layout.addLayout(row)

    def _section(self, title, items, make):
        if not items:
            return
        self.box.addWidget(_label(f"<b>{title} ({len(items)})</b>"))
        for item in items:
            frame = QFrame()
            frame.setFrameShape(QFrame.Shape.StyledPanel)
            inner = QVBoxLayout(frame)
            inner.setSpacing(4)
            make(inner, item)
            self.box.addWidget(frame)

    # -- rows ----------------------------------------------------------------------
    def _tick(self, name, on=True) -> QCheckBox:
        tick = QCheckBox()
        tick.setChecked(on)
        tick.setAccessibleName(name)
        tick.toggled.connect(lambda _on: self.refresh())
        return tick

    def _card_row(self, inner, card):
        added, is_quote = self.changes.added(card["id"]) is not None, card["type"] == E.QUOTE.value
        row = {"card": card, "added": added, "tick": self._tick("Add this card", not added and not card.get("check"))}
        top = QHBoxLayout()
        top.addWidget(row["tick"])
        if is_quote:
            top.addWidget(_label("<b>Quote</b>"), 1)
        else:
            row["type"] = self._type_box(card["type"])
            top.addWidget(row["type"], 1)
        inner.addLayout(top)
        if is_quote:
            inner.addWidget(_label(f"“{escape(card['text'])}”"))
            inner.addWidget(_label(self._source_line(card), small=True))
            row["note"] = QLineEdit(card.get("note") or "")
            row["note"].setPlaceholderText("Note saved with the highlight (optional)")
            row["note"].setAccessibleName("Note for this quote")
            inner.addWidget(row["note"])
        else:
            row["text"] = self._editor(card["text"], "Card text")
            inner.addWidget(row["text"])
            if card.get("note"):
                row["note"] = QLineEdit(card["note"])
                row["note"].setAccessibleName("Note on this card")
                inner.addWidget(row["note"])
            details = self._fields(card)
            if details:
                inner.addWidget(_label(details, small=True))
        if card.get("check"):
            inner.addWidget(with_icon(_label(escape(card["check"]), small=True), "warning"))
        if added:
            row["tick"].setEnabled(False)
            inner.addWidget(_label("<i>Already on the board.</i>", small=True))
        self.card_rows.append(row)

    def _type_box(self, current):
        box = QComboBox()
        for item in card_types(self.changes.registry):
            if item.type_key != E.QUOTE.value:
                box.addItem(item.display_name, item.type_key)
        box.setCurrentIndex(max(0, box.findData(current)))
        box.setAccessibleName("Card type")
        return box

    @staticmethod
    def _editor(text, name):
        editor = QPlainTextEdit(text)
        editor.setAccessibleName(name)
        editor.setTabChangesFocus(True)
        lines = min(5, 1 + text.count("\n") + len(text) // LINE_CHARS)
        editor.setFixedHeight(lines * editor.fontMetrics().lineSpacing() + 22)
        return editor

    @staticmethod
    def _source_line(card):
        source = card.get("source") or {}
        page = page_text(source.get("source_locator") or {"page": source.get("page")})
        line = ", ".join(filter(None, [escape(str(source.get("doc_name") or "Unknown source")), page]))
        return line + (" · the model's copy was not exact, so this is the source's own wording" if card.get("corrected") else "")

    def _names(self, type_key):
        blueprint = self.changes.registry.get_entity_blueprint(type_key)
        return {item.key: item.label for item in model_fields(blueprint)}

    def _fields(self, card):
        names = self._names(card["type"])
        return " · ".join(f"{escape(names[key])}: {escape(str(value))}" for key, value in (card.get("fields") or {}).items()
                          if key in names and str(value) not in {"", card["text"]})

    def _edit_row(self, inner, edit):
        reason = self.changes.edit_state(edit)
        row = {"edit": edit, "tick": self._tick("Change this card", not reason), "editors": {}}
        top = QHBoxLayout()
        top.addWidget(row["tick"])
        top.addWidget(_label(f"<b>{escape(edit['title'])}</b>"), 1)
        inner.addLayout(top)
        names = {**self._names(edit["type"]), "text": "Text", "note": "Note"}
        for key, value in edit["after"].items():
            before = edit["before"].get(key)
            old = escape(str(before)) if before not in (None, "") else "<i>empty</i>"
            if key in {"text", "note"}:
                inner.addWidget(_label(f"{names[key]} now: {old}", small=True))
                row["editors"][key] = self._editor(str(value), f"New {names[key].lower()}")
                inner.addWidget(row["editors"][key])
            else:
                inner.addWidget(_label(f"{escape(names.get(key, key))}: {old} → <b>{escape(str(value))}</b>"))
        if reason:
            row["tick"].setEnabled(False)
            inner.addWidget(_label(f"<i>{escape(reason)}</i>", small=True))
        self.edit_rows.append(row)

    def _link_row(self, inner, link):
        row = {"link": link, "tick": self._tick("Add this connection")}
        top = QHBoxLayout()
        top.addWidget(row["tick"])
        name = self.changes.registry.get_relation_blueprint(link["type"]).display_name
        shown = link["label"] if name.lower() == "connection" and link.get("label") else name
        note = f"<br><small>{escape(link['note'])}</small>" if link.get("note") else ""
        top.addWidget(_label(f"{escape(link['source_title'])} <b>→ {escape(shown)} →</b> {escape(link['target_title'])}{note}"), 1)
        inner.addLayout(top)
        self.link_rows.append(row)

    # -- state ---------------------------------------------------------------------
    def refresh(self) -> None:
        """Connections follow their cards; the button says how much will change."""
        if not hasattr(self, "add_button"):
            return
        missing = {row["card"]["id"] for row in self.card_rows if not row["added"] and not row["tick"].isChecked()}
        for row in self.link_rows:
            row["tick"].setEnabled(not missing & {row["link"]["source"], row["link"]["target"]})
        count = sum(self._on(row) for row in self.card_rows + self.edit_rows + self.link_rows)
        self.add_button.setEnabled(bool(count))
        self.add_button.setText(f"Add {count} to board" if count else "Add to board")
        self.all_button.setText("Untick all" if count else "Tick all")

    @staticmethod
    def _on(row) -> bool:
        return row["tick"].isEnabled() and row["tick"].isChecked()

    def toggle_all(self) -> None:
        on = self.all_button.text() == "Tick all"
        for row in self.card_rows + self.edit_rows + self.link_rows:
            row["tick"].setChecked(on)

    def set_busy(self, busy: bool) -> None:
        self.box.parentWidget().setEnabled(not busy)
        self.all_button.setEnabled(not busy)
        self.add_button.setEnabled(not busy)
        if busy:
            self.add_button.setText("Highlighting quotes…")
        else:
            self.refresh()

    # -- result --------------------------------------------------------------------
    def chosen(self) -> dict:
        cards = [self._card_value(row) for row in self.card_rows if self._on(row)]
        edits = [{**row["edit"], "after": {**row["edit"]["after"],
                                           **{key: box.toPlainText().strip() for key, box in row["editors"].items()}}}
                 for row in self.edit_rows if self._on(row)]
        on_board = [row["card"] for row in self.card_rows if row["added"]]
        return {"cards": [card for card in cards + on_board if card["text"]], "edits": edits,
                "links": [row["link"] for row in self.link_rows if self._on(row)],
                "trace_id": self.proposal.get("trace_id"), "workspace_id": self.proposal.get("workspace_id") or 1}

    @staticmethod
    def _card_value(row) -> dict:
        card = dict(row["card"])
        if "text" in row:
            card["text"] = row["text"].toPlainText().strip()
            card["type"] = row["type"].currentData()
        if "note" in row:
            card["suggested_note"], card["note"] = card.get("note") or "", row["note"].text().strip()
        return card

    def apply(self) -> None:
        chosen = self.chosen()              # read first: a busy window has every tick box disabled
        self.set_busy(True)
        if not self.changes.apply(chosen):
            self.set_busy(False)
