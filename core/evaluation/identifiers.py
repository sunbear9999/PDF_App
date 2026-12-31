"""One way to write a DOI, an ISSN and a journal name, for the data build and for every lookup.

The journal files are keyed with these functions: after changing ``name_key``, raise
``KEY_VERSION`` and rebuild them (``release/build_data.py``). Papyrus refuses files with another version.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable, List
from urllib.parse import unquote

KEY_VERSION = 1

_DOI = re.compile(r"10\.\d{4,9}(?:\.\d+)*/\S+", re.I)
_DOI_PREFIX = re.compile(r"^(?:https?://)?(?:(?:dx|www)\.)*doi\.org/|^(?:info:)?doi\s*[:/]?\s*", re.I)
HYPHENS = {code: "-" for code in (0x2010, 0x2011, 0x2012, 0x2013, 0x2212)} | {0xAD: None, 0x200B: None, 0x2060: None}
_CLOSING = {")": "(", "]": "[", ">": "<", "}": "{"}
_ISSN = re.compile(r"(?<![\dXx-])(\d{4})\s?[-‐‑–−]?\s?(\d{3}[\dXx])(?![\dXx-])")
_ISSN_IN_TEXT = re.compile(r"\b[ep]?-?ISSN(?:-L)?\b[^\dA-Z]{0,4}(?:\((?:print|online|electronic|linking)\)[:\s]*)?"
                           r"(\d{4}[-‐‑–−]\d{3}[\dXx])\b", re.I)
_NOT_WORD = re.compile(r"[^\w]+", re.UNICODE)


def normalize_doi(value: str | None) -> str:
    """``10.x/y`` in lower case with plain hyphens, or an empty string when the text holds no DOI."""
    text = unicodedata.normalize("NFKC", str(value or "")).translate(HYPHENS).strip().strip("\"'<> \t")
    is_link = text.lower().startswith(("http://", "https://"))
    text = _DOI_PREFIX.sub("", text)
    if is_link or "%2f" in text.lower():
        text = unquote(text)
    found = _DOI.search(text)
    if not found:
        return ""
    doi = found.group(0)
    if is_link:
        doi = re.split(r"[?#]", doi, maxsplit=1)[0]
    while doi:
        last = doi[-1]
        if last in ".,;:'\"" or (last in _CLOSING and doi.count(last) > doi.count(_CLOSING[last])):
            doi = doi[:-1]
        else:
            break
    return doi.lower() if not doi.endswith("/") else ""


def normalize_issn(value: str | None) -> str:
    """``12345678`` when the number and its check digit are right, otherwise an empty string."""
    found = _ISSN.search(str(value or ""))
    if not found:
        return ""
    digits = (found[1] + found[2]).upper()
    total = sum(int(digit) * weight for digit, weight in zip(digits, range(8, 1, -1)))
    check = (11 - total % 11) % 11
    return digits if digits[-1] == ("X" if check == 10 else str(check)) else ""


def show_issn(issn: str) -> str:
    return f"{issn[:4]}-{issn[4:]}" if len(issn) == 8 else issn


def split_issns(value: str | Iterable[str] | None) -> List[str]:
    """Every valid ISSN in a field such as ``"0028-0836, 1476-4687"``, in order."""
    parts = re.split(r"[,;|/\s]+", value) if isinstance(value, str) else list(value or ())
    return list(dict.fromkeys(filter(None, map(normalize_issn, parts))))


def find_issns(text: str) -> List[str]:
    """ISSNs a page names as such. A bare number is never taken for one."""
    return list(dict.fromkeys(filter(None, (normalize_issn(m[1]) for m in _ISSN_IN_TEXT.finditer(text or "")))))


def name_key(name: str | None) -> str:
    """The whole name without case, accents, punctuation or a leading "the". Never a part of it."""
    text = unicodedata.normalize("NFKD", str(name or "").replace("&", " and ")).casefold()
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = " ".join(_NOT_WORD.sub(" ", text).split())
    return text[4:] if text.startswith("the ") else text
