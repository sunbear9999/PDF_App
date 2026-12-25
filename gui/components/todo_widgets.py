"""Live widgets inside to-dos, and openers for the built-in add points.

A to-do's ``widget`` spec (``{"type": "term_card", …}``) is rebuilt here into a small
working widget for the To-do detail pane: a quote, an entity chip that opens it, a merge
decision with Merge / Keep separate, a search card with its search buttons. An unknown
type (a plugin that is not loaded) shows its fields as plain text, so nothing is lost.

Plugins add types with ``register_widget(type, factory)`` where
``factory(app_context, item, parent) -> QWidget``; ``unregister_widget`` removes them.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, Optional, Tuple

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from gui.components.flow_layout import FlowLayout
from gui.icons import with_icon

Factory = Callable[[Any, Dict[str, Any], QWidget], QWidget]
_FACTORIES: Dict[str, Factory] = {}
PLAIN_LIMIT = 800


def register_widget(widget_type: str, factory: Factory) -> None:
    _FACTORIES[widget_type] = factory


def unregister_widget(widget_type: str) -> None:
    _FACTORIES.pop(widget_type, None)


def build_widget(app_context, item: Dict[str, Any], parent: QWidget) -> Optional[QWidget]:
    """The live widget for ``item`` (None when it has none); falls back to plain text on error."""
    spec = item.get("widget") or {}
    if not spec:
        return None
    factory = _FACTORIES.get(str(spec.get("type") or ""))
    if factory is not None:
        try:
            return factory(app_context, item, parent)
        except Exception as exc:                     # a plugin widget failed: keep the data visible
            return plain_widget(item, parent, f"This card could not be shown ({exc}).")
    return plain_widget(item, parent)


# ----------------------------------------------------------------- helpers
def _frame(parent: QWidget) -> Tuple[QFrame, QVBoxLayout]:
    frame = QFrame(parent)
    frame.setFrameShape(QFrame.Shape.StyledPanel)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(8, 6, 8, 6)
    layout.setSpacing(4)
    return frame, layout


def _label(text: str, parent: QWidget, *, italic: bool = False, bold: bool = False) -> QLabel:
    label = QLabel(text, parent)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    font = label.font()
    font.setItalic(italic)
    font.setBold(bold)
    label.setFont(font)
    return label


def _button(text: str, tip: str, parent: QWidget, callback) -> QPushButton:
    button = QPushButton(text, parent)
    button.setToolTip(tip)
    button.clicked.connect(lambda _=False: callback())
    return button


def plain_widget(item: Dict[str, Any], parent: QWidget, problem: str = "") -> QWidget:
    """Any widget spec as text: what a card held, when its type is not available."""
    spec = {k: v for k, v in (item.get("widget") or {}).items() if k != "type"}
    frame, layout = _frame(parent)
    if problem:
        layout.addWidget(_label(problem, frame))
    text = json.dumps(spec, ensure_ascii=False, indent=1)
    layout.addWidget(_label(text if len(text) <= PLAIN_LIMIT else text[:PLAIN_LIMIT] + "…", frame))
    frame.setAccessibleName(f"Saved {item.get('widget', {}).get('type', 'card')}")
    return frame


# ---------------------------------------------------------------- built-ins
def quote_widget(app_context, item, parent) -> QWidget:
    spec = item.get("widget") or {}
    frame, layout = _frame(parent)
    layout.addWidget(_label(f"“{spec.get('text', '')}”", frame, italic=True))
    if spec.get("where"):
        layout.addWidget(_label(f"— {spec['where']}", frame))
    frame.setAccessibleName("Quoted passage")
    return frame


def entity_chip(app_context, item, parent) -> QWidget:
    spec = item.get("widget") or {}
    frame, layout = _frame(parent)
    row = QHBoxLayout()
    row.addWidget(with_icon(_label(str(spec.get("name", "")) + (f" · {spec['type_label']}" if spec.get("type_label") else ""),
                                   frame, bold=True), "user"), 1)
    row.addWidget(_button("Open in Intelligence", "Show this entity in People & Places.", frame,
                          lambda: open_entity(app_context, item, parent)))
    layout.addLayout(row)
    frame.setAccessibleName("Entity")
    return frame


def merge_decision(app_context, item, parent) -> QWidget:
    spec = item.get("widget") or {}
    frame, layout = _frame(parent)
    layout.addWidget(_label(f"“{spec.get('first', '')}”  ↔  “{spec.get('second', '')}”", frame, bold=True))
    if spec.get("reason"):
        layout.addWidget(_label(spec["reason"], frame))
    row = FlowLayout()
    for name, text, command, tip in (
            ("merge", "Merge…", "entity_merge", "Open the merge with both sides and the sentence, ready to confirm."),
            ("not_equal", "Keep separate…", "entity_never_merge", "Open the decision set to keep these two apart."),
            ("subgroup", "Review…", "entity_subgroup", "Open the decision to group one under the other or connect them.")):
        row.addWidget(with_icon(_button(text, tip, frame, lambda c=command: open_decision(app_context, spec, c)), name))
    layout.addLayout(row)
    layout.addWidget(_label("Ticked automatically when you decide either way.", frame))
    frame.setAccessibleName("Merge decision")
    return frame


def term_card(app_context, item, parent) -> QWidget:
    from gui.components.external_search import EXTERNAL_SEARCH_BUTTONS, engine_button, open_external_search
    spec = item.get("widget") or {}
    term = str(spec.get("term") or "")
    frame, layout = _frame(parent)
    layout.addWidget(_label(term + (f"   [{spec['angle']}]" if spec.get("angle") else ""), frame, bold=True))
    if spec.get("description"):
        layout.addWidget(_label(spec["description"], frame))
    row = FlowLayout()
    for label, engine in [tuple(b) for b in spec.get("buttons") or []] or EXTERNAL_SEARCH_BUTTONS:
        button = engine_button(_button("", "", frame, lambda e=engine: _search(app_context, item, e, term, open_external_search)),
                               label, engine)
        button.setToolTip(f"Search {button.text()} for this term.")
        row.addWidget(button)
    row.addWidget(_button("Copy", "Copy this search to the clipboard.", frame,
                          lambda: QApplication.clipboard().setText(term)))
    layout.addLayout(row)
    frame.setAccessibleName("Search card")
    return frame


def _search(app_context, item, engine: str, term: str, opener) -> None:
    opener(app_context, engine, term)
    from gui.components.todo_add import resolve_linked
    resolve_linked(app_context, "search_term", (item.get("link") or {}).get("ref") or "", f"Searched {engine}")


# ----------------------------------------------------------------- openers
def open_entity(app_context, item, parent=None) -> bool:
    link = item.get("link") or {}
    manager = getattr(app_context, "dock_manager", None)
    dock = manager.spawn("intelligence") if manager is not None and link.get("artifact_id") else None
    widget = dock.widget() if dock is not None else None
    if widget is None or not hasattr(widget, "reveal_entity"):
        return False
    widget.reveal_entity(link["artifact_id"], link.get("name") or "")
    return True


def open_decision(app_context, spec: Dict[str, Any], command: str = "entity_merge") -> bool:
    from core.events.domains.intelligence_events import IntelligenceIntent, ReviewDecisionPayload
    bus = getattr(app_context, "bus", None)
    if bus is None or not spec.get("artifact_id"):
        return False
    bus.intelligence_action_requested.emit(IntelligenceIntent.REVIEW_DECISION, ReviewDecisionPayload(
        spec["artifact_id"], command, {"target_id": spec.get("target_id") or ""}))
    return True


def open_place(app_context, item, parent=None) -> bool:
    """A passage or claim without an artifact: open its file, go to its page, find its words."""
    link = item.get("link") or {}
    path = link.get("path") or ""
    bus = getattr(app_context, "bus", None)
    if not path or bus is None:
        return False
    from core.events.domains.document_events import DocumentIntent, DocumentPayload
    bus.document_action_requested.emit(DocumentIntent.OPEN, DocumentPayload(path=path))
    page = link.get("page")
    quote = str((item.get("widget") or {}).get("text") or "")[:120]
    if isinstance(page, int):
        QTimer.singleShot(120, lambda: bus.document_action_requested.emit(
            DocumentIntent.JUMP_TO_LOCATION, DocumentPayload(path=path, page_num=page)))
    elif quote:
        QTimer.singleShot(120, lambda: bus.document_action_requested.emit(
            DocumentIntent.FIND_TEXT, DocumentPayload(path=path, text=quote)))
    return True


def install_builtins() -> None:
    from gui.components import todo_links
    for widget_type, factory in (("quote", quote_widget), ("entity_chip", entity_chip),
                                 ("merge_decision", merge_decision), ("term_card", term_card)):
        _FACTORIES.setdefault(widget_type, factory)
    linked = lambda key: (lambda item: bool((item.get("link") or {}).get(key)))  # noqa: E731
    todo_links.register_opener("entity", open_entity, linked("artifact_id"))
    todo_links.register_opener("merge_review", lambda ctx, item, parent: open_decision(ctx, item.get("link") or {}),
                               linked("artifact_id"))
    for kind in ("passage", "claim"):
        todo_links.register_opener(kind, open_place, linked("path"))
    import gui.components.todo_plan  # noqa: F401  (plan steps and concept chips register themselves)


install_builtins()
