from core.citation_formatter import CitationFormatter


RECORD = {
    "title": "Evening Star, Image 4",
    "journal": "Evening Star",
    "date": "1903-06-15",
    "year": "1903",
    "edition": "1",
    "page": "4",
    "archive": "Library of Congress",
    "url": "https://www.loc.gov/item/example",
    "accessed": "2026-07-27",
    "item_type": "newspaperArticle",
}


def test_existing_formatter_handles_archive_fields_in_all_styles():
    for style in ("APA", "MLA", "Chicago"):
        formatted = CitationFormatter(style).format_entry(RECORD)
        assert "Evening Star" in formatted
        assert "p. 4" in formatted
        assert "Library of Congress" in formatted
        assert "https://www.loc.gov/item/example" in formatted
