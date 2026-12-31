"""Where a reference list stops: the acknowledgements, licence and contact lines printed after it.

Without this the last reference swallows the rest of the page, and with it the paper's own DOI.
"""
from __future__ import annotations

import re
from typing import Callable, Optional

_BACK_MATTER = re.compile(
    r"^\W*(?:acknowledge?ments?|author(?:s[’']?|[’']s)?\s+contributions?|credit\s+authorship\s+contribution\s+statement|"
    r"(?:declaration\s+of\s+)?(?:competing|conflicts?\s+of|conflicting)\s+interests?(?:\s+statement)?|"
    r"additional\s+information|supplementary\s+(?:information|materials?)|supporting\s+information|"
    r"(?:data|code|data\s+and\s+code)\s+availability(?:\s+statement)?|funding(?:\s+information)?|"
    r"ethics\s+declarations?|publisher[’']s\s+note|open\s+access|reprints\s+and\s+permissions?|"
    r"about\s+the\s+authors?|author\s+(?:information|biograph(?:y|ies)))\W*$", re.I)
_NUMBER = re.compile(r"^\s*[\[(]?(\d{1,3})[.)\]]")


class ListTail:
    """Says, line by line, whether the text after a back-matter heading is still outside the list.

    A margin column can print the acknowledgements beside the list, so the list may go on: with the next
    number, or, in a list without numbers, with a line that opens with an author and a year.
    """

    def __init__(self, numbered: bool, opens_entry: Callable[[str], bool]) -> None:
        self._numbered, self._opens_entry, self._outside = numbered, opens_entry, False
        self._last = 0

    def skips(self, line: str) -> bool:
        number = self._number(line)
        if _BACK_MATTER.match(line.strip()) and len(line.strip()) <= 60:
            self._outside = True
        elif self._outside:
            goes_on = number == self._last + 1 if self._numbered else self._opens_entry(line.strip())
            self._outside = not goes_on
        if not self._outside and number is not None and (number == self._last + 1 or not self._last):
            self._last = number
        return self._outside

    def _number(self, line: str) -> Optional[int]:
        found = _NUMBER.match(line) if self._numbered else None
        return int(found.group(1)) if found else None
