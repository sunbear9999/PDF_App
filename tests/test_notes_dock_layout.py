"""Notes-dock GUI regressions.

Two user-visible symptoms are covered:
  * "a bunch of empty windows kept popping up and disappearing" — a widget made
    visible before it has a parent is a top-level window, so Qt maps and then
    unmaps a bare frame for every card built.
  * the dock could not be dragged narrow once Discovery was in use, because one
    toolbar row of combo boxes and labelled buttons set the dock's minimum width.
"""
import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QWidget

from core.extraction.deterministic import ExtractedEntityGroup, ExtractedMention


@pytest.fixture(scope="module")
def app():
    # Another test module may have installed a bare QCoreApplication, which
    # cannot host widgets; Qt aborts the process rather than raising.
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


@pytest.fixture
def toplevel_watch(monkeypatch):
    """Record every widget made visible while it is still parentless."""
    shown = []
    original_set_visible = QWidget.setVisible
    original_show = QWidget.show

    def record(widget):
        if widget.isWindow() and widget.parent() is None:
            shown.append(type(widget).__name__)

    def patched_set_visible(self, visible):
        if visible:
            record(self)
        return original_set_visible(self, visible)

    def patched_show(self):
        record(self)
        return original_show(self)

    monkeypatch.setattr(QWidget, "setVisible", patched_set_visible)
    monkeypatch.setattr(QWidget, "show", patched_show)
    return shown


def _group(entity_type="ORG", canonical="Acme Corporation", mentions=3):
    return ExtractedEntityGroup(
        canonical_text=canonical,
        entity_type=entity_type,
        mentions=[
            ExtractedMention(text=canonical, context="context sentence", page_num=i)
            for i in range(mentions)
        ],
        extra_properties={"source_count": 2, "description": ""},
    )


def test_item_card_list_creates_no_top_level_windows(app, toplevel_watch):
    from gui.base.widgets import ItemCardList

    card_list = ItemCardList(lambda raw: raw)
    card_list.set_items([
        {"title": "A title", "badge": "PDF", "subtitle": "sub", "meta": "meta"},
        {"title": "Another", "badge": "", "subtitle": "", "meta": ""},
    ])
    assert toplevel_watch == []




def test_notes_dock_has_no_discovery_tab(app):
    """Entities and citations live in the Intelligence dock; the Notes dock keeps only notes."""
    from gui.docks.notes_dock import NotesTab
    tab = NotesTab(None)
    assert [tab.tab_widget.tabText(i) for i in range(tab.tab_widget.count())] == ["Notes"]
    tab.deleteLater()
