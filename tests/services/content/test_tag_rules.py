from core.services.content.tag_rules import TagRule, TagRuleEngine


SOURCES = [
    {"path": "/books/Water Law.pdf", "title": "Water Law", "source_type": "pdf", "mime_type": "application/pdf"},
    {"path": "/cases/Tax_Code.docx", "title": "Tax Code", "source_type": "docx", "mime_type": "application/vnd.test"},
    {"path": "/notes/history.txt", "title": "History", "source_type": "txt", "mime_type": "text/plain"},
]


def test_tag_rules_cover_source_metadata_fields_and_operators():
    engine = TagRuleEngine()
    assert engine.matching_paths(SOURCES, TagRule("name", "contains", "law")) == [
        "/books/Water Law.pdf"
    ]
    assert engine.matching_paths(SOURCES, TagRule("folder", "ends_with", "cases")) == [
        "/cases/Tax_Code.docx"
    ]
    assert engine.matching_paths(SOURCES, TagRule("extension", "equals", "PDF")) == [
        "/books/Water Law.pdf"
    ]
    assert engine.matching_paths(SOURCES, TagRule("source_type", "regex", "^(doc|txt)")) == [
        "/cases/Tax_Code.docx", "/notes/history.txt"
    ]


def test_untagged_only_excludes_any_already_tagged_source():
    rule = TagRule("path", "contains", "/", untagged_only=True)
    matches = TagRuleEngine().matching_paths(SOURCES, rule, {"/books/Water Law.pdf"})
    assert matches == ["/cases/Tax_Code.docx", "/notes/history.txt"]


def test_invalid_regular_expression_is_reported():
    rule = TagRule("name", "regex", "[")
    try:
        TagRuleEngine().matching_paths(SOURCES, rule)
    except ValueError as exc:
        assert "unterminated" in str(exc).lower()
    else:
        raise AssertionError("invalid regex should fail validation")
