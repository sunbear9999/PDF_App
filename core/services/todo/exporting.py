"""Plain-text bridges: Markdown export of a list, and reading the old "To find" scratchpad.

Pure functions over the dicts ``TodoService.tree`` returns; no database access.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from core.models.todo_models import TodoAddRequest

TO_FIND_KEY = "to_find"            # the Reading List's old app-managed scratchpad
_CHECK_LINE = re.compile(r"^\s*(?:[-*]\s*)?(☐|☑|☒|✓|\[ \]|\[x\]|\[X\])\s*(.+?)\s*$")
_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.I)
_TITLE_AFTER_YEAR = re.compile(r"\((?:\d{4}[a-z]?|n\.d\.)\)\.\s*(.+?)\.(?:\s|$)")
_MARK = {"todo": "[ ]", "ongoing": "[ ] ▶", "waiting": "[ ] ⏸", "done": "[x]", "dropped": "[x] ~~"}


def normalise_key(text: str) -> str:
    """Same normalisation the Reading List used for its scratchpad keys."""
    return " ".join(re.sub(r"[^\w\s./:-]", " ", str(text or "").casefold()).split())


def work_key(doi: str = "", title: str = "") -> str:
    """Duplicate key of a cited work: its DOI when known, else its normalised title."""
    return normalise_key(doi) if doi else normalise_key(title)


def scratch_lines_to_requests(text: str) -> List[TodoAddRequest]:
    """``☐ Author (Year). Title. DOI — cited in …`` lines → "Source to find" requests."""
    requests: List[TodoAddRequest] = []
    for line in str(text or "").splitlines():
        match = _CHECK_LINE.match(line)
        if not match:
            continue
        mark, body = match.groups()
        doi_match = _DOI.search(body)
        doi = doi_match.group(1).rstrip(".,;") if doi_match else ""
        title_match = _TITLE_AFTER_YEAR.search(body)
        title = title_match.group(1) if title_match else ""
        head, _sep, context = body.partition(" — ")
        key = work_key(doi, title)
        requests.append(TodoAddRequest(
            title=f"Find: {head.strip()}", kind="source_to_find", note=context.strip(),
            link={"ref": key, "doi": doi, "title": title, "text": head.strip()} if key else {},
            status="done" if mark not in ("☐", "[ ]") else "todo",
            origin={"action": "import_scratchpad", "label": "Imported from the To find scratchpad"}))
    return requests


def to_markdown(tree: Dict[str, Any]) -> str:
    """A list as Markdown checkboxes: one heading per group, children indented two spaces."""
    lst = tree.get("list") or {}
    lines = [f"# {lst.get('title') or 'To-do'}", ""]
    items = tree.get("items") or []
    by_parent: Dict[Optional[str], List[Dict[str, Any]]] = {}
    for item in items:
        by_parent.setdefault(item.get("parent_id"), []).append(item)
    top = by_parent.get(None, [])
    ungrouped = [i for i in top if not i.get("group_id")]
    _emit(lines, ungrouped, by_parent, 0)
    for group in tree.get("groups") or []:
        members = [i for i in top if i.get("group_id") == group["group_id"]]
        if not members:
            continue
        lines += ["", f"## {(group.get('icon') + ' ') if group.get('icon') else ''}{group['title']}", ""]
        _emit(lines, members, by_parent, 0)
    return "\n".join(lines).rstrip() + "\n"


def _emit(lines: List[str], items: List[Dict[str, Any]], by_parent: Dict, depth: int) -> None:
    for item in items:
        status = item.get("status") or "todo"
        title = item.get("title") or ""
        if status == "dropped":
            title = f"{title}~~"
        extras = []
        if item.get("priority"):
            extras.append("!" * int(item["priority"]))
        if item.get("due"):
            extras.append(f"due {item['due']}")
        if status == "waiting" and item.get("status_reason"):
            extras.append(f"waiting on {item['status_reason']}")
        suffix = f" ({', '.join(extras)})" if extras else ""
        lines.append(f"{'  ' * depth}- {_MARK.get(status, '[ ]')} {title}{suffix}")
        for note_line in str(item.get("note") or "").splitlines():
            if note_line.strip():
                lines.append(f"{'  ' * (depth + 1)}> {note_line.strip()}")
        _emit(lines, by_parent.get(item["item_id"], []), by_parent, depth + 1)
