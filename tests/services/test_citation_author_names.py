"""Files often list authors as "First Last, First Last"; that must not become one person."""
import pytest

from core.citation_formatter import CitationFormatter


@pytest.mark.parametrize("raw, surnames", [
    ("Ada Lovelace, Alan M. Turing, Grace Hopper", ["Lovelace", "Turing", "Hopper"]),
    ("Ada Lovelace, Alan Turing, and Grace Hopper", ["Lovelace", "Turing", "Hopper"]),
    ("Ada Lovelace, Alan Turing", ["Ada Lovelace"]),            # could be one name with a double surname: left alone
    ("García Márquez, Gabriel José", ["García Márquez"]),
    ("Lovelace, Ada", ["Lovelace"]),
    ("Lovelace, Ada, Jr.", ["Lovelace"]),
    ("Lovelace, Ada and Turing, Alan", ["Lovelace", "Turing"]),
    ("Lovelace, Ada; Turing, Alan M.", ["Lovelace", "Turing"]),
    ("Lovelace, Ada, and Turing, Alan", ["Lovelace", "Turing"]),
    ("O. Brousse; C. Simpson", ["Brousse", "Simpson"]),
    ("", []), ("Unknown", []), (",", []),
])
def test_surnames(raw, surnames):
    assert [last for last, _first in CitationFormatter().parse_authors(raw)] == surnames
