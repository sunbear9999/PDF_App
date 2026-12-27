"""Headless checks: resolved anchors navigate without text search.

No ``__init__.py`` here on purpose — a ``tests/gui`` package would shadow the
application's ``gui`` package.
"""
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui.components.intelligence_view_builders import navigation_status_text
from gui.components.pdf_anchor_navigation import show_pdf_anchor
from gui.components.source_viewer_host import SourceViewerHost
from PySide6.QtWidgets import QApplication

from gui.components.artifact_source_navigator import ArtifactSourceNavigator


def _target(**overrides):
    target = {
        "artifact_id": "a1", "precision": "exact", "granularity": "char_range",
        "source_id": "s1", "source_path": "/papers/x.pdf", "source_type": "pdf",
        "navigable": True, "reason": "Exact recorded source span.",
        "spans": [{"page_index": 2, "block_id": "s1_p2_b0", "char_start": 4,
                   "char_end": 9, "quote": "court", "rects": [[10, 20, 30, 40]],
                   "time_start": None, "time_end": None}],
    }
    target.update(overrides)
    return target


class _Viewer:
    """Has no search bar: any attempt to drive search raises AttributeError."""
    def __init__(self):
        self.navigated = 0

    def navigate_to_current_hit(self):
        self.navigated += 1


def test_pdf_anchor_highlights_recorded_rects_without_search():
    viewer = _Viewer()
    assert show_pdf_anchor(viewer, "/papers/x.pdf", _target()["spans"])
    assert viewer.navigated == 1
    (hit,) = viewer.search_hits
    assert (hit["pdf"], hit["page"]) == ("/papers/x.pdf", 2)
    assert tuple(hit["rect"]) == (10, 20, 30, 40)
    assert viewer.current_search_text == ""


def test_page_only_anchor_jumps_without_highlight():
    viewer = _Viewer()
    spans = [{"page_index": 5, "rects": []}]
    assert show_pdf_anchor(viewer, "/papers/x.pdf", spans)
    assert viewer.search_hits == []
    assert viewer.search_phrase_hits[0]["page"] == 5


def test_host_dispatches_typed_anchor_by_source_type_not_basename():
    calls = []
    registry = SimpleNamespace(get_citation_source_handler=lambda kind: SimpleNamespace(
        callback=lambda locator, ctx: calls.append((kind, locator))))
    host = SimpleNamespace(jumps=0, _ctx=SimpleNamespace(plugin_extension_registry=registry))
    assert SourceViewerHost.navigate_to_target(host, _target())
    assert host.jumps == 1
    kind, locator = calls[0]
    assert kind == "pdf"
    assert locator["source_id"] == "s1" and locator["path"] == "/papers/x.pdf"
    assert locator["anchor"]["spans"][0]["rects"] == [[10, 20, 30, 40]]


def test_host_does_not_navigate_to_missing_source():
    calls = []
    registry = SimpleNamespace(get_citation_source_handler=lambda kind: calls.append(kind))
    host = SimpleNamespace(jumps=0, _ctx=SimpleNamespace(plugin_extension_registry=registry))
    target = _target(precision="missing_source", navigable=False, spans=[])
    assert not SourceViewerHost.navigate_to_target(host, target)
    assert calls == [] and host.jumps == 0


def test_navigator_reports_precision_and_skips_unavailable_sources():
    navigated, reports = [], []
    ctx = SimpleNamespace(viewer=SimpleNamespace(navigate_to_target=navigated.append))
    navigator = ArtifactSourceNavigator(ctx, reports.append)
    navigator._navigate_resolved(_target(precision="repaired"))
    assert reports[-1].startswith("Location repaired")
    assert len(navigated) == 1
    missing = _target(precision="missing_source", navigable=False,
                      reason="The source file is missing: /x.pdf")
    navigator._navigate_resolved(missing)
    assert "missing" in reports[-1] and len(navigated) == 1
    navigator.shutdown()
    navigator._navigate_resolved(_target())
    assert len(navigated) == 1


def test_navigator_resolves_on_worker_and_navigates():
    app = QApplication.instance() or QApplication([])
    navigated, reports = [], []
    resolver = SimpleNamespace(resolve=lambda artifact_id: SimpleNamespace(
        to_dict=lambda: _target(artifact_id=artifact_id)))
    ctx = SimpleNamespace(source_anchor_resolver=resolver,
                          viewer=SimpleNamespace(navigate_to_target=navigated.append))
    navigator = ArtifactSourceNavigator(ctx, reports.append)
    assert navigator.navigate("a9")
    worker = navigator._workers[0]
    worker.wait(5000)
    for _ in range(20):
        app.processEvents()
    assert navigated and navigated[0]["artifact_id"] == "a9"
    assert reports[0] == "Locating source…" and reports[-1].startswith("Exact")


def test_status_text_names_every_precision():
    for precision in ("exact", "repaired", "coarse", "missing_source", "unresolved"):
        assert navigation_status_text({"precision": precision})


def test_quote_navigation_falls_back_to_search_only_when_unresolved():
    navigated, fallbacks = [], []
    ctx = SimpleNamespace(viewer=SimpleNamespace(navigate_to_target=navigated.append))
    navigator = ArtifactSourceNavigator(ctx, lambda _text: None)
    navigator._navigate_resolved(_target(precision="unresolved", navigable=False), None,
                                 lambda: fallbacks.append(1))
    assert fallbacks == [1] and navigated == []
    navigator._navigate_resolved(_target(precision="repaired"), None, lambda: fallbacks.append(2))
    assert fallbacks == [1] and len(navigated) == 1


def test_results_from_a_closed_project_do_not_navigate():
    navigated = []
    ctx = SimpleNamespace(viewer=SimpleNamespace(navigate_to_target=navigated.append))
    navigator = ArtifactSourceNavigator(ctx, lambda _text: None)
    stale = SimpleNamespace(generation=navigator._generation)
    navigator._on_project_closing()
    navigator._navigate_resolved(_target(), stale, None)
    assert navigated == []


def test_host_jump_routes_quotes_through_the_resolver():
    calls = []
    navigator = SimpleNamespace(navigate_quote=lambda hint, quote, fallback: calls.append(
        (hint, quote)) or True)
    host = SimpleNamespace(jumps=0, _quote_navigator=lambda: navigator,
                           _legacy_jump=lambda *_a: calls.append("legacy"))
    SourceViewerHost.jump_to_source(host, "x.pdf", "a quote")
    assert calls == [({"doc_name": "x.pdf"}, "a quote")]
