"""Open DOI: offered only for a valid DOI, and opened only by the user's click."""
from PySide6.QtCore import QPoint
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication

from gui.components import open_doi
from gui.components.link_preview_card import LinkPreviewCard


def opened(monkeypatch):
    urls = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: urls.append(url.toString()) or True)
    return urls


def hit(**extra):
    return {"label": "Reference 93", "target_page": 4, "preview_text": "Hoffman JS.", "target_artifact_id": "a", **extra}


def test_only_a_valid_doi_becomes_an_address():
    assert open_doi.doi_url("10.1186/s12940‐016‐0103‐6") == "https://doi.org/10.1186/s12940-016-0103-6"
    assert open_doi.doi_url("10.1061/(ASCE)UP.1943<x>#a") == "https://doi.org/10.1061/(asce)up.1943%3Cx%3E%23a"
    for bad in ("", None, "javascript:alert(1)", "file:///etc/passwd", "https://example.org/a"):
        assert open_doi.doi_url(bad) == "" and not open_doi.open_doi(bad)


def test_the_card_offers_the_doi_and_opens_it_only_on_a_click(monkeypatch):
    urls = opened(monkeypatch)
    _app, card = QApplication.instance() or QApplication([]), LinkPreviewCard()
    card.show_hit(hit(doi="10.3390/cli8010012"), QPoint(10, 10))
    assert card.doi.isVisible() and "doi.org/10.3390/cli8010012" in card.doi.toolTip() and urls == []
    card.doi.click()
    assert urls == ["https://doi.org/10.3390/cli8010012"]
    card.close()


def test_the_card_hides_the_button_without_a_doi_and_follows_the_chosen_reference(monkeypatch):
    urls = opened(monkeypatch)
    _app, card = QApplication.instance() or QApplication([]), LinkPreviewCard()
    card.show_hit(hit(), QPoint(10, 10))
    assert card.doi.isHidden()
    card.show_hit(hit(alternatives=[hit(doi="10.1000/one"), hit(doi=""), hit(doi="10.1000/three")]), QPoint(10, 10))
    card.targets.setCurrentIndex(1)
    assert card.doi.isHidden()
    card.targets.setCurrentIndex(2)
    card.doi.click()
    assert urls == ["https://doi.org/10.1000/three"]
    card.close()


def test_the_citations_view_opens_the_selected_entry(monkeypatch):
    from types import SimpleNamespace
    from gui.docks.intelligence_dock_commands import IntelligenceDockCommands
    urls, said = opened(monkeypatch), []
    dock = IntelligenceDockCommands()
    dock.nav_status = SimpleNamespace(setText=said.append)
    rows = [{"artifact_type": "citation_entry", "metadata": {"doi": "10.1000/abc"}}]
    dock._selected_rows = lambda _view: rows
    dock._open_reference_doi("citations")
    rows[0]["metadata"] = {}
    dock._open_reference_doi("citations")
    rows.clear()
    dock._open_reference_doi("citations")
    assert urls == ["https://doi.org/10.1000/abc"]
    assert said == [open_doi.NO_DOI, "Select one bibliography entry to open its DOI."]
