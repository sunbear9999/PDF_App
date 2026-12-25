"""The "Sources" part of a grounded Brainstorm answer: what was cited, what was only supplied, and how it was found.

Titles, pages and passages come from Papyrus's records, never from the model. Cards are built
when the section is opened, so a long history stays light.
"""
from __future__ import annotations

from typing import Any, Dict, List

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from gui.components.methodology.commands import SourceOpener

LIMIT_NOTE = ("Papyrus checked that every citation points to a passage it supplied. Whether the passage supports the "
              "sentence is for you to judge: open it and read on.")


def _label(text: str, parent: QWidget, muted: bool = False) -> QLabel:
    label = QLabel(parent)
    label.setTextFormat(Qt.TextFormat.PlainText)          # document text is never read as markup
    label.setText(text)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                  | Qt.TextInteractionFlag.TextSelectableByKeyboard)
    label.setProperty("muted", muted)
    return label


class SourceCard(QFrame):
    def __init__(self, card: Dict[str, Any], section: "MethodologySourcesSection") -> None:
        super().__init__(section)
        self.card = card
        self.setObjectName("methodologyCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        head = QHBoxLayout()
        self.toggle = QToolButton(self)
        self.toggle.setText(card["label"])
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setAccessibleName(f"Show passage {card['label']} from {card['title']}")
        self.toggle.toggled.connect(self._show_passage)
        head.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignTop)
        head.addWidget(_label(self._reference(), self), 1)
        read = QPushButton("Read in Papyrus", self)
        read.setToolTip("Open the document at this passage and highlight it.")
        read.setAccessibleName(f"Read {card['label']} in Papyrus")
        read.clicked.connect(lambda: section.opener.open_card(card))
        head.addWidget(read, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        self.body = QWidget(self)
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 4, 0, 0)
        self.passage = _label(card["text"], self.body)
        body.addWidget(self.passage)
        details = self._details()
        if details:
            body.addWidget(_label(details, self.body, muted=True))
        copy = QPushButton("Copy passage", self.body)
        copy.clicked.connect(self._copy)
        body.addWidget(copy, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.body)
        self._show_passage(False)

    def _reference(self) -> str:
        card = self.card
        authors = ", ".join(card.get("authors") or [])
        where = " › ".join(card.get("section") or [])
        return "\n".join(part for part in (
            card["title"], " · ".join(p for p in (authors, str(card.get("published") or "")) if p),
            " · ".join(p for p in (where, card.get("page", "")) if p)) if part)

    def _details(self) -> str:
        card = self.card
        if card.get("kind") != "methodology":
            return "From this project's sources."
        parts = [f"Licence: {card['licence']}" if card.get("licence") else "Licence: not recorded",
                 card.get("attribution", ""), f"Found by searching for “{card['search']}”" if card.get("search") else ""]
        return "\n".join(part for part in parts if part)

    def _show_passage(self, shown: bool) -> None:
        self.body.setVisible(shown)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(f"{self.card['text']}\n\n— {self._reference().replace(chr(10), ', ')}")


class MethodologySourcesSection(QFrame):
    def __init__(self, payload: Dict[str, Any], app_context: Any, theme: Dict[str, Any], parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("methodologySources")
        self.payload, self.cards = payload, {}
        self.cited: List[Dict[str, Any]] = [c for c in payload.get("cited") or [] if isinstance(c, dict)]
        self.supplied = [c for c in payload.get("supplied") or [] if isinstance(c, dict)]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        for text in self._warnings():
            layout.addWidget(_label(text, self))
        self.toggle = QToolButton(self)
        self.toggle.setCheckable(True)
        self.toggle.setText(self._title())
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.toggled.connect(self._expand)
        layout.addWidget(self.toggle)
        self.body = QWidget(self)
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(8, 0, 0, 0)
        layout.addWidget(self.body)
        self.body.hide()
        self.status = _label("", self, muted=True)
        layout.addWidget(self.status)
        self.status.hide()
        self.opener = SourceOpener(app_context, self._report, self)
        self.update_theme(theme or {})

    @property
    def labels(self) -> List[str]:
        """Ids that become links in the answer."""
        return [card["label"] for card in self.cited]

    def reveal(self, label: str) -> None:
        """An inline citation was clicked: show its passage."""
        self.toggle.setChecked(True)
        card = self.cards.get(label)
        if card is not None:
            card.toggle.setChecked(True)
            card.toggle.setFocus(Qt.FocusReason.OtherFocusReason)

    # ------------------------------------------------------------- wording
    def _title(self) -> str:
        profile = (self.payload.get("profile") or {}).get("name", "")
        if self.payload.get("status") != "grounded" and not self.cited and not self.supplied:
            return f"How this was searched · {profile}" if profile else "How this was searched"
        return f"Sources: {len(self.cited)} cited, {len(self.supplied)} more supplied · {profile}"

    def _warnings(self) -> List[str]:
        payload, found = self.payload, []
        profile = payload.get("profile") or {}
        status = payload.get("status")
        if profile.get("fell_back"):
            found.append(f"The chosen profile no longer exists, so “{profile.get('name', '')}” was used.")
        if status == "insufficient":
            found.append(f"“{profile.get('name', '')}” has no guidance that fits this question. "
                         "This answer is general advice, not based on your methods books.")
        elif status == "unavailable":
            found.append("No indexed methods books were available. This answer is general advice.")
        elif status == "grounded" and not any(c.get("kind") == "methodology" for c in self.cited):
            found.append("This answer did not cite any of the methods passages it was given.")
        rejected = payload.get("rejected") or []
        if rejected:
            found.append(f"{len(rejected)} citation(s) were removed because they matched no supplied passage "
                         f"({', '.join(rejected)}).")
        for item in (payload.get("misquoted") or [])[:3]:
            found.append(f"Not a real quotation from {item.get('label')}: “{item.get('quote')}”")
        return found

    def _method_text(self) -> str:
        plan, search = self.payload.get("plan") or {}, self.payload.get("search") or {}
        lines = [f"Research help identified: {plan['task']}" if plan.get("task") else "",
                 f"Stages: {', '.join(plan['stage_labels'])}" if plan.get("stage_labels") else "",
                 f"Searched the books for: {'; '.join(plan['searches'])}" if plan.get("searches") else "",
                 f"Then also: {'; '.join(search['second_pass'])}" if search.get("second_pass") else "",
                 f"Nothing found for: {'; '.join(search['unanswered'])}" if search.get("unanswered") else "",
                 search.get("note") or "", LIMIT_NOTE if self.cited else ""]
        return "\n".join(line for line in lines if line)

    # ------------------------------------------------------------ building
    def _expand(self, shown: bool) -> None:
        if shown and not self.body_layout.count():
            self._group("Cited in the answer", self.cited)
            self._group("Given to the model but not cited", self.supplied)
            self.body_layout.addWidget(_label(self._method_text(), self.body, muted=True))
            self.update_theme(self._theme)
        self.body.setVisible(shown)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)

    def _group(self, title: str, cards: List[Dict[str, Any]]) -> None:
        if not cards:
            return
        self.body_layout.addWidget(_label(title, self.body, muted=True))
        for card in cards:
            self.cards[card["label"]] = SourceCard(card, self)
            self.body_layout.addWidget(self.cards[card["label"]])

    def _report(self, text: str) -> None:
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def update_theme(self, theme: Dict[str, Any]) -> None:
        self._theme = theme
        text, muted, border = theme.get("text_main", "#fff"), theme.get("text_muted", "#aaa"), theme.get("border", "#444")
        self.setStyleSheet(
            f"QLabel {{ color: {text}; background: transparent; }} QLabel[muted=\"true\"] {{ color: {muted}; }}"
            f"QToolButton {{ color: {text}; background: transparent; border: none; font-weight: bold; padding: 3px; }}"
            f"QToolButton:focus, QPushButton:focus {{ border: 1px solid {theme.get('accent', '#b366ff')}; border-radius: 4px; }}"
            f"QPushButton {{ color: {text}; background: {theme.get('bg_input', '#2b2b2b')}; border: 1px solid {border};"
            f" border-radius: 4px; padding: 4px 8px; }}"
            f"QFrame#methodologyCard {{ border: 1px solid {border}; border-radius: 6px; "
            f"background: {theme.get('bg_panel', '#292a2d')}; }}")


__all__ = ["MethodologySourcesSection", "SourceCard"]
