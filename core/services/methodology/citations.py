"""Citation ids in an answer, checked against what Papyrus actually supplied.

The model may only cite ``M1``, ``M2`` … (methods passages) and ``P1`` … (project evidence).
Titles, sections, pages and passage text always come from Papyrus's records, never from the
answer. An id that was not supplied is taken out of the text and counted. This checks where
a citation points and that quoted words are really there; it does not judge the reasoning.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

LINK_SCHEME = "papyrus-cite"
REMOVED_MARK = "[unverified]"
_ID = r"[MP]\s?\d{1,3}"
_GROUP = re.compile(rf"[\[【(]\s*(?:sources?:?\s*)?({_ID}(?:\s*(?:,|;|&|and)\s*{_ID})*)\s*[\])】](?!\()", re.I)
_NAMED = re.compile(r"\b((?:passage|source|citation)s?\s+)([MP]\d{1,3})(?![\w\]-])", re.I)     # "M1" alone may be a tank or a money supply
_QUOTE = re.compile(r"[\"“]([^\"“”\n]{25,600})[\"”]([^\"“”\n]{0,40}?)\[([MP]\d+)")


def find_ids(text: str) -> List[str]:
    return [i.upper().replace(" ", "") for i in re.findall(_ID, text, re.I)]


def validate(answer: str, supplied: Dict[str, str]) -> Tuple[str, List[str], List[str]]:
    """(answer with only valid ids, cited ids in order, rejected ids). ``supplied``: id → passage text."""
    cited: List[str] = []
    rejected: List[str] = []

    def group(match) -> str:
        good = []
        for found in find_ids(match.group(1)):
            (good if found in supplied else rejected).append(found)
        good = list(dict.fromkeys(good))
        cited.extend(good)
        return "".join(f"[{found}]" for found in good) or REMOVED_MARK

    def named(match) -> str:
        """"as passage M2 explains" is a citation written without brackets."""
        found = match.group(2).upper()
        if found not in supplied:
            return match.group(0)
        cited.append(found)
        return f"{match.group(1)}[{found}]"
    text = _NAMED.sub(named, _GROUP.sub(group, answer or ""))
    return text, list(dict.fromkeys(cited)), list(dict.fromkeys(rejected))


def unmatched_quotes(answer: str, supplied: Dict[str, str]) -> List[Dict[str, str]]:
    """Quoted wording attributed to a passage that does not contain it."""
    found = []
    for quote, _between, label in _QUOTE.findall(answer or ""):
        passage = supplied.get(label)
        parts = [_plain(part) for part in re.split(r"\.\.\.|…|\[[^\]]*\]", quote) if len(_plain(part)) > 3]
        if passage is not None and parts and not all(part in _plain(passage) for part in parts):
            found.append({"label": label, "quote": quote})
    return found


def linked(markdown: str, labels) -> str:
    """Turn supplied ids into links the chat widget handles."""
    known = set(labels)
    return re.sub(r"\[([MP]\d{1,3})\](?!\()",
                  lambda m: f"[\\[{m.group(1)}\\]]({LINK_SCHEME}:{m.group(1)})" if m.group(1) in known else m.group(0),
                  markdown or "")


def without_markers(text: str) -> str:
    """Earlier answers go back into the conversation without their ids, which mean something else now."""
    return re.sub(r"\s?\[[MP]\d{1,3}\]", "", text or "").replace(REMOVED_MARK, "")


def _plain(text: str) -> str:
    text = text.replace("’", "'").replace("‘", "'").casefold()
    return " ".join(re.findall(r"\w+(?:'\w+)*", text))     # apostrophes inside words only: inner quote marks vary


def methodology_card(label: str, passage: Dict[str, Any]) -> Dict[str, Any]:
    """Everything needed to show and reopen a citation, kept with the chat message."""
    source, location, details = passage["source"], passage["location"], passage["source"]["metadata"]
    return {
        "label": label, "kind": "methodology", "passage_id": passage["id"], "version_id": passage["version_id"],
        "source_id": source["id"], "source_type": source["source_type"], "title": source["title"],
        "authors": list(details.get("authors") or []), "publisher": details.get("publisher", ""),
        "published": details.get("published", ""), "section": list(passage["section"]), "page": page_label(location),
        "page_index": location.get("page"), "text": passage["text"], "licence": details.get("licence", ""),
        "licence_url": details.get("licence_url", ""), "attribution": details.get("attribution", ""),
        "source_url": details.get("source_url", ""), "search": passage.get("search", ""),
    }


def project_card(label: str, block: Dict[str, Any]) -> Dict[str, Any]:
    locator = block.get("locator") or {}
    page = locator.get("page")
    return {"label": label, "kind": "project", "title": block.get("doc_name", ""), "authors": [],
            "source_id": block.get("source_id", ""), "source_type": block.get("source_type", ""),
            "artifact_id": block.get("artifact_id", ""), "artifact_type": block.get("artifact_type", ""),
            "source_locator": locator, "section": [], "text": block["text"],
            "page": f"p. {page + 1}" if isinstance(page, int) else ""}


def page_label(location: Dict[str, Any]) -> str:
    """Printed pages when the PDF records them, with the position in the file when they differ."""
    page = location.get("page")
    if page is None:
        return ""
    last = location.get("page_end")
    first_file, last_file = str(page + 1), str((page if last is None else last) + 1)
    first = str(location.get("printed_page") or "") or first_file
    physical = _pages(first_file, last_file)
    printed = _pages(first, str(location.get("printed_end") or "") or (last_file if first == first_file else first))
    return printed if printed == physical else f"{printed} ({physical} of the file)"


def _pages(first: str, last: str) -> str:
    return f"p. {first}" if first == last else f"pp. {first}–{last}"
