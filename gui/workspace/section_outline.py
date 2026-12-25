"""Section outline export: a Section's synthesized claims, in order, with their best evidence.

The order and the claims come from the rollup engine's ``METRIC_OUTLINE`` (Synthesizes
edges, sorted by their ``order``); the evidence is the claim's strongest supporters
from ``METRIC_CONTRIBUTORS``. Citations use ``citation_manager.format_in_text`` when the
evidence has a document, else the source title and page. Output is Markdown on the
clipboard, or a new essay in the Essay Writer (one ``EssayIntent.SAVE``).
"""
from __future__ import annotations

import html
import uuid
from typing import Any, Dict, List, Optional

from core.models.ontology_model import EntityType
from core.ontology import rollup_contract as C
from gui.icons import with_icon

EVIDENCE_PER_CLAIM = 2
QUOTE_CHARS = 220


def _props(node) -> Dict[str, Any]:
    return getattr(node, "entity_properties", {}) or {}


def _metrics(node) -> Dict[str, Any]:
    return _props(node).get("computed_metrics") or {}


def card_text(node) -> str:
    """What the card says: the quote for a source-backed card (its note is the user's comment), else its text."""
    props = _props(node)
    backed = getattr(node, "is_source_backed_entity", None)
    quote = node.quote_text() if callable(backed) and backed() and hasattr(node, "quote_text") else ""
    text = (quote or props.get("title") or getattr(node, "note", "") or props.get("text") or props.get("exact_text")
            or getattr(node, "quote", "") or props.get("description") or props.get("condition_text")
            or props.get("metric") or "")
    return " ".join(str(text).split())


_text = card_text


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def citation_for(view, node) -> str:
    """In-text citation for an evidence card, or its source title and page, or ''."""
    pdf_path = getattr(node, "pdf_path", None)
    manager = getattr(getattr(view, "_ctx", None), "citation_manager", None)
    if pdf_path and manager is not None:
        try:
            text = manager.format_in_text(pdf_path, getattr(node, "page_num", None))
            if text:
                return str(text)
        except Exception:
            pass
    props = _props(node)
    title = props.get("source_title") or ""
    page = props.get("page_number")
    if page in (None, "") and isinstance(getattr(node, "page_num", None), int):
        page = node.page_num + 1
    if title:
        return f"{title}, p. {page}" if page not in (None, "") else str(title)
    return ""


def outline_rows(view, section) -> List[Dict[str, Any]]:
    """``[{claim, role, evidence: [{text, cite}], against}]`` in the section's order."""
    rows = []
    for row in _metrics(section).get(C.METRIC_OUTLINE) or []:
        claim = view.nodes.get(row.get("node_id"))
        if claim is None:
            continue
        contributors = _metrics(claim).get(C.METRIC_CONTRIBUTORS) or {}
        evidence = []
        for evidence_id in contributors.get("for") or []:
            item = view.nodes.get(evidence_id)
            if item is None:
                continue
            evidence.append({"text": _short(_text(item), QUOTE_CHARS), "cite": citation_for(view, item)})
            if len(evidence) >= EVIDENCE_PER_CLAIM:
                break
        rows.append({"claim": _text(claim) or row.get("label") or "Untitled claim",
                     "role": row.get("role_in_section") or "main_point", "evidence": evidence,
                     "against": len(contributors.get("against") or [])})
    return rows


def section_title(section) -> str:
    return _text(section) or "Untitled section"


def _role(role: str) -> str:
    return "" if role in ("", "main_point") else role.replace("_", " ")


def to_markdown(title: str, rows: List[Dict[str, Any]]) -> str:
    lines = [f"## {title}", ""]
    if not rows:
        lines.append("_No claims are synthesized into this section yet. Connect claims to it with Synthesizes._")
    for number, row in enumerate(rows, 1):
        role = _role(row["role"])
        lines.append(f"{number}. **{row['claim']}**" + (f" _({role})_" if role else ""))
        for item in row["evidence"]:
            cite = f" ({item['cite']})" if item["cite"] else ""
            lines.append(f"   - “{item['text']}”{cite}")
        if not row["evidence"]:
            lines.append("   - _No supporting evidence on the board yet._")
        if row["against"]:
            lines.append(f"   - _{row['against']} item(s) of evidence against this claim._")
    return "\n".join(lines).rstrip() + "\n"


def to_html(title: str, rows: List[Dict[str, Any]]) -> str:
    esc = html.escape
    parts = [f"<h2>{esc(title)}</h2>"]
    if not rows:
        return parts[0] + "<p><em>No claims are synthesized into this section yet.</em></p>"
    parts.append("<ol>")
    for row in rows:
        role = _role(row["role"])
        parts.append(f"<li><strong>{esc(row['claim'])}</strong>" + (f" <em>({esc(role)})</em>" if role else ""))
        items = [f"<li>“{esc(item['text'])}”" + (f" ({esc(item['cite'])})" if item["cite"] else "") + "</li>"
                 for item in row["evidence"]]
        if row["against"]:
            items.append(f"<li><em>{row['against']} item(s) of evidence against this claim.</em></li>")
        if items:
            parts.append("<ul>" + "".join(items) + "</ul>")
        parts.append("</li>")
    parts.append("</ol>")
    return "".join(parts)


def copy_outline(view, section) -> str:
    from PySide6.QtWidgets import QApplication
    text = to_markdown(section_title(section), outline_rows(view, section))
    QApplication.clipboard().setText(text)
    _notify(f"Copied the outline of “{_short(section_title(section), 40)}” as Markdown.")
    return text


def send_to_essay(view, section, essay_id: Optional[str] = None) -> str:
    """Save the outline as a new essay and open it in any Essay Writer that is showing."""
    from core.events.domains.tool_events import EssayIntent, EssayPayload
    title = section_title(section)
    essay_id = essay_id or str(uuid.uuid4())
    content = to_html(title, outline_rows(view, section))
    bus = getattr(view, "bus", None)
    if bus is None:
        return ""
    bus.essay_action_requested.emit(EssayIntent.SAVE, EssayPayload(essay_id=essay_id, title=f"Outline: {title}",
                                                                    content=content))
    _open_in_essay_writers(view, essay_id)
    _notify(f"Saved the outline as the essay “Outline: {_short(title, 40)}”. Open it in the Essay Writer.")
    return essay_id


def _open_in_essay_writers(view, essay_id: str) -> None:
    try:
        from gui.docks.essay_dock import EssayTab
    except Exception:
        return
    window = view.window() if hasattr(view, "window") else None
    for tab in (window.findChildren(EssayTab) if window is not None else []):
        try:
            # Save what is open first, as the dock's own essay picker does, then switch.
            tab.save_essay_state(callback_after=lambda tab=tab: tab.load_essay(essay_id))
        except Exception:
            continue


def _notify(text: str) -> None:
    try:
        from core.services.notifications import notify
        notify(text, "info", key="workspace.section_outline")
    except Exception:
        pass


def add_menu_items(menu, view, node) -> None:
    if getattr(node, "entity_type", "") != EntityType.SECTION.value:
        return
    copy = with_icon(menu.addAction("Copy Outline with Citations"), "clipboard")
    copy.setToolTip("Markdown of the synthesized claims in order, each with its strongest evidence.")
    copy.triggered.connect(lambda _=False: copy_outline(view, node))
    essay = with_icon(menu.addAction("Send Outline to Essay Writer"), "note")
    essay.setToolTip("Save the outline as a new essay you can write from.")
    essay.triggered.connect(lambda _=False: send_to_essay(view, node))
