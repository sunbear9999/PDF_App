"""Dock filter bars, generic tabs, dark palette, help links and tooltips (real worker threads)."""
import sqlite3
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QAction, QPalette
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.registries.intelligence_view_registry import IntelligenceViewRegistry, builtin_intelligence_views
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.deterministic_graph_analysis_service import DeterministicGraphAnalysisService
from gui.components.artifact_form import field_label
from gui.docks.intelligence_dock import IntelligenceDockWidget
from gui.registry.action_spec import ActionRegistry
from gui.theme.app_palette import base_rules, build_palette, link_color
from tests.gui.components.test_intelligence_paging_gui import wait_for

APP = QApplication.instance() or QApplication([])
DARK = {"bg_main": "#1e1e1e", "bg_panel": "#2b2b2b", "bg_input": "#333333", "text_main": "#ffffff",
        "text_muted": "#aaaaaa", "border": "#555555", "accent": "#0078D7", "accent_hover": "#0055ff"}


@pytest.fixture
def dock():
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False))
    pm.list_sources = lambda **_: [{"id": "a", "title": "A.pdf"}]
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    records = [ArtifactRecord(artifact_id="note1", source_id="a", artifact_type="document_note", exact_text="1 See Roys 1939.",
                              metadata={"reference_number": "1"}, locator={"page": 4}),
               ArtifactRecord(artifact_id="toc1", source_id="a", artifact_type="toc_entry", exact_text="Introduction")]
    for index, (name, kind, count) in enumerate([("Maya", "NORP", 40), ("1700", "DATE", 90), ("Roys", "PERSON", 30)]):
        records.append(ArtifactRecord(artifact_id=f"e{index}", artifact_type="entity", exact_text=name,
                                      metadata={"entity_type": kind, "mention_count": count}))
        records.append(ArtifactRecord(artifact_id=f"m{index}", source_id="a", artifact_type="entity_mention",
                                      parent_artifact_id=f"e{index}", exact_text=name))
    pm.db_intelligence.upsert_artifacts(records)
    registry = IntelligenceViewRegistry()
    for spec in builtin_intelligence_views():
        registry.register(spec)
    artifacts = ArtifactService(project_manager=pm)
    ctx = SimpleNamespace(project_manager=pm, artifact_service=artifacts, action_registry=ActionRegistry(),
                          intelligence_view_registry=registry,
                          deterministic_graph_analysis_service=DeterministicGraphAnalysisService(pm, artifacts))
    widget = IntelligenceDockWidget(ctx)
    wait_for(lambda: widget._refresh_worker is None)
    yield widget
    widget.close()
    wait_for(lambda: widget._refresh_worker is None)


def choose(dock, view_id):
    dock.tabs.setCurrentIndex(next(i for i in range(dock.tabs.count())
                                   if dock.tabs.widget(i).property("intelligence_view_id") == view_id))
    wait_for(lambda: dock._refresh_worker is None)
    return dock._panels[view_id]


def names(panel):
    return [panel.tree.topLevelItem(i).text(1) for i in range(panel.tree.topLevelItemCount())]


def test_non_overview_views_are_built_only_when_selected(dock):
    assert dock._panels == {}
    panel = choose(dock, "entities")
    assert dock._panels == {"entities": panel}


def test_people_tab_lists_names_by_mentions_without_dates_and_sorts(dock):
    panel = choose(dock, "entities")
    assert names(panel) == ["Maya", "Roys"]
    assert panel.filter_bar.menus["entity_type"].counts == {"DATE": 1, "NORP": 1, "PERSON": 1}
    panel.filter_bar.sort.setCurrentIndex(panel.filter_bar.sort.findData("alpha_desc"))
    wait_for(lambda: dock._refresh_worker is None and names(panel) == ["Roys", "Maya"])
    panel.filter_bar.menus["entity_type"]._clear()
    wait_for(lambda: dock._refresh_worker is None and "1700" in names(panel))


def test_tab_titles_show_ampersands_and_every_tab_has_a_description(dock):
    titles = [dock.tabs.tabText(i) for i in range(dock.tabs.count())]
    assert "People && Places" in titles and titles[1:3] == ["On this page", "Explore"]
    assert all(dock.tabs.tabToolTip(i) for i in range(dock.tabs.count()))


def test_notes_and_contents_tabs_list_their_records(dock):
    assert names(choose(dock, "notes")) == ["1 See Roys 1939."]
    assert choose(dock, "notes").tree.topLevelItem(0).text(0) == "Note 1"
    assert names(choose(dock, "contents")) == ["Introduction"]


def test_explore_switches_to_entity_rows_with_mention_sorting(dock):
    panel = choose(dock, "artifacts")
    assert panel.filter_bar.menus["artifact_type"].counts["entity"] == 3
    panel.filter_bar.menus["artifact_type"].selected = {"entity"}
    panel.filter_bar.sort.setCurrentIndex(panel.filter_bar.sort.findData("mentions_desc"))
    wait_for(lambda: dock._refresh_worker is None and names(panel) == ["1700", "Maya", "Roys"])
    assert panel.tree.topLevelItem(1).text(0) == "Group" and panel.tree.topLevelItem(1).text(2).startswith("1 mention")


def test_toolbar_actions_and_buttons_have_tooltips(dock):
    panel = choose(dock, "entities")
    actions = {a.text(): a.toolTip() for a in panel.findChildren(QAction) if a.text()}
    for label in ("Verify", "Merge selected…", "Jump to source", "Expand inspector…"):
        assert actions[label] and actions[label] != label
    toolbar = dock.toolbar
    for control in (toolbar.follow, toolbar.review, toolbar.more, toolbar.scope, toolbar.search):
        assert control.toolTip()
    more = {a.text(): a.toolTip() for a in toolbar.more.menu().actions() if a.text()}
    assert set(more) == {"Run missing stages", "Processing details…", "Go to “On this page”",
                         "Purge source intelligence…"}
    assert all(more.values()) and list(more)[-1].startswith("Purge")     # destructive last, after a separator


def test_dark_palette_covers_dialogs_lists_and_links():
    palette = build_palette(DARK)
    assert palette.color(QPalette.ColorRole.Window).name() == "#1e1e1e"
    assert palette.color(QPalette.ColorRole.Base).lightnessF() < 0.3
    assert palette.color(QPalette.ColorRole.Text).name() == "#ffffff"
    assert QApplication.palette().color(QPalette.ColorRole.Base) is not None
    rules = base_rules(DARK)
    for selector in ("QDialog", "QAbstractItemView", "QHeaderView::section", "QGroupBox", "QToolButton", "QToolTip"):
        assert selector in rules
    assert link_color(DARK) != DARK["accent"]          # lighter, readable on dark backgrounds


def test_help_link_is_a_small_flat_focusable_button():
    dialog = QDialog()
    label = field_label(None, "metadata.entity_type", "Type", dialog)
    button = label.findChild(QPushButton)
    assert button.isFlat() and button.text() == "?" and button.objectName() == "fieldHelpLink"
    assert button.accessibleName() == "Explain Type" and button.width() <= 14
    assert button.focusPolicy() != button.focusPolicy().NoFocus


def test_explore_entities_expand_to_their_mentions(dock):
    panel = choose(dock, "artifacts")
    panel.filter_bar.menus["artifact_type"].selected = {"entity"}
    panel.filter_bar.menus["artifact_type"].changed.emit()
    wait_for(lambda: dock._refresh_worker is None and panel.tree.topLevelItemCount() == 3)
    assert all(panel.tree.topLevelItem(i).childCount() == 1 for i in range(3))
    assert panel.tree.topLevelItem(0).child(0).text(0) == "mention"


def _connection_ctx(dock):
    service = dock.ctx.artifact_service
    service.db.upsert_artifacts([ArtifactRecord(artifact_id="sent", source_id="a", artifact_type="sentence",
                                                exact_text="Roys described the Maya towns.")])
    for pair in (("e2", "e0"),):
        service.link_artifacts(*pair, "co_occurs_with", confidence=0.6, evidence_artifact_ids=["sent"],
                               metadata={"reason": {"rule": "same_sentence", "surfaces": ["Roys", "Maya"]}})
    return dock.ctx


def test_connection_panel_shows_the_sentence_with_names_in_bold_and_saves(dock):
    from gui.components.connection_review_panel import ConnectionReviewPanel
    ctx = _connection_ctx(dock)
    panel = ConnectionReviewPanel(ctx, cycle=True)
    panel.start_cycle()
    wait_for(lambda: not panel.runner.busy and panel.card is not None)
    assert "<b>Roys</b> described the <b>Maya</b> towns." == panel.sentence.text()
    assert panel.progress.text().startswith("1 connection")
    panel.kind.setCurrentIndex(panel.kind.findData("member_of"))
    panel.save()
    wait_for(lambda: not panel.runner.busy and panel.card is None)
    assert "Nothing left" in panel.sentence.text()
    panel.undo()
    wait_for(lambda: not panel.runner.busy and panel.card is not None)
    assert panel.card["review_state"] == "unreviewed"
    panel.shutdown()


def test_grouping_review_lists_suggested_merges(dock):
    from gui.components.knowledge_decision_panel import KnowledgeDecisionPanel
    service = dock.ctx.artifact_service
    service.db.upsert_artifacts([ArtifactRecord(artifact_id="e9", artifact_type="entity", exact_text="The Maya",
                                                metadata={"entity_type": "NORP", "mention_count": 2})])
    panel = KnowledgeDecisionPanel(dock.ctx)
    panel.configure("e0", "entity_merge")
    wait_for(lambda: not panel.suggester.busy and panel.suggested.count() > 1)
    assert panel.suggested.itemData(1) == "e9" and "Same name" in panel.suggested.itemText(1)
    panel._suggestion_chosen(1)
    assert panel.candidates.currentData() == "e9"
    panel.shutdown()


def test_inspector_shows_the_sentence_around_a_mention_with_the_mention_in_bold():
    from PySide6.QtWidgets import QLabel
    from gui.components.artifact_inspector import ArtifactInspector
    inspector = ArtifactInspector(None)
    inspector.show_record({"artifact_id": "m", "artifact_type": "entity_mention", "exact_text": "Landa"},
                          editor_context={"mention_sentence": {"text": "Then Landa & co. left.", "start": 5, "end": 10, "page": 2}},
                          load_context=False, force=True)
    texts = [label.text() for label in inspector.findChildren(QLabel)]
    assert "Then <b>Landa</b> &amp; co. left." in texts
    inspector.shutdown()


def test_review_issues_offers_possible_duplicates_with_both_entities_filled(dock):
    from gui.components.dialogs.intelligence_review_dialog import IntelligenceReviewDialog
    service = dock.ctx.artifact_service
    service.db.upsert_artifacts([ArtifactRecord(artifact_id="e9", artifact_type="entity", exact_text="The Maya",
                                                metadata={"entity_type": "NORP", "mention_count": 2})])
    from core.registries.intelligence_review_registry import IntelligenceReviewRegistry, builtin_review_issues
    service.review_registry = dock.ctx.intelligence_review_registry = IntelligenceReviewRegistry()
    for spec in builtin_review_issues():
        service.review_registry.register(spec)
    dialog = IntelligenceReviewDialog(dock.ctx)
    dialog.queue.setCurrentIndex(dialog.queue.findData("merges"))
    wait_for(lambda: not dialog.runner.busy and dialog.decision.identity == "e9" and not dialog.decision.runner.busy)
    assert dialog.decision.payload["target_id"] == "e0" and "Same name" in dialog.progress.text()
    dialog.close()


def test_umbrella_entity_lists_its_subgroups_with_their_own_mentions(dock):
    dock.ctx.artifact_service.set_entity_parent("e2", "e0")        # Roys under Maya, for the tree shape
    panel = choose(dock, "entities")
    dock.pager.reset()
    wait_for(lambda: dock._refresh_worker is None and panel.tree.topLevelItemCount() == 2)
    maya = panel.tree.topLevelItem(0)
    assert maya.text(1) == "Maya" and "1 subgroup" in maya.text(2)
    sub = maya.child(0)
    assert sub.text(0).startswith("subgroup") and sub.text(1) == "Roys" and sub.child(0).text(0) == "mention"


def test_grouping_review_can_make_a_subgroup_or_connect_instead(dock):
    from gui.components.knowledge_decision_panel import KnowledgeDecisionPanel
    panel = KnowledgeDecisionPanel(dock.ctx)
    panel.configure("e2", "entity_merge", {"target_id": "e0"})
    wait_for(lambda: not panel.runner.busy and not panel.suggester.busy)
    panel.mode.setCurrentIndex(panel.mode.findData("entity_connect"))
    wait_for(lambda: not panel.runner.busy and bool(panel.preview) and panel.candidates.findData("e0") >= 0)
    assert panel.connection_kind.isVisibleTo(panel) and "stay separate" in panel.status.text()
    panel.connection_kind.setCurrentIndex(panel.connection_kind.findData("member_of"))
    panel.confirm()
    wait_for(lambda: not panel.runner.busy and panel.receipt is not None)
    kinds = [r[0] for r in dock.ctx.artifact_service.db._conn.execute(
        "SELECT edge_type FROM intelligence_edge_assertions WHERE source_artifact_id='e2' AND review_state='verified'")]
    assert kinds == ["member_of"]
    panel.undo()
    wait_for(lambda: not panel.runner.busy and "undone" in panel.status.text())
    panel.shutdown()


def test_saving_the_project_saves_an_edit_in_progress():
    from PySide6.QtCore import QObject, Signal
    from gui.components.artifact_inspector import ArtifactInspector

    class Bus(QObject):
        project_saved = Signal(object, object)
        project_clearing_started = Signal()
        intelligence_state_changed = Signal(object, object)
    bus = Bus()
    inspector = ArtifactInspector(None, app_context=SimpleNamespace(bus=bus))
    calls = []
    inspector.save = lambda: calls.append("save")
    inspector.form = SimpleNamespace(has_changes=True)
    bus.project_saved.emit(None, None)
    inspector.form = SimpleNamespace(has_changes=False)
    bus.project_saved.emit(None, None)
    assert calls == ["save"]
    inspector.shutdown()


def test_an_entity_in_the_inspector_expands_to_all_its_mentions_and_jumps(dock):
    from gui.components.artifact_inspector import ArtifactInspector
    inspector = ArtifactInspector(None, app_context=dock.ctx)
    inspector.show_record(dock.ctx.artifact_service.db.get_artifact("e0"), load_context=False, force=True)
    listing = inspector.mention_list
    assert not listing.isHidden() and listing.tree.isHidden()
    listing.toggle.setChecked(True)
    wait_for(lambda: not listing.runner.busy and listing.tree.topLevelItemCount() == 1)
    jumped = []
    listing.navigator.navigate = jumped.append
    listing.tree.setCurrentItem(listing.tree.topLevelItem(0))
    listing.jump()
    assert jumped == ["m0"]
    inspector.show_record({"artifact_id": "m0", "artifact_type": "entity_mention"}, load_context=False, force=True)
    assert listing.isHidden()                      # only entities have the list
    inspector.shutdown()


def test_tag_menus_narrow_by_any_or_every_tag_and_by_document_tags():
    from gui.components.intelligence_filter_bar import ChoiceMenu
    tags, documents = ChoiceMenu("tag"), ChoiceMenu("source_tag")
    tags.set_counts({"key": 2, "treaty": 1})
    tags.selected = {"key", "treaty"}
    assert tags.query_values() == {"tag_filters": ["key", "treaty"], "tag_logic": "OR"}
    tags._toggle_require_all(True)
    assert tags.query_values()["tag_logic"] == "AND" and tags.state()["require_all"]
    documents.selected = {"Law"}
    assert documents.query_values() == {"source_tags": ["Law"]} and documents._name("Law") == "Law"
    assert ChoiceMenu("artifact_type")._name("locallaws.holding") == "Holding"


def test_reveal_entity_opens_people_and_places_on_the_whole_project_and_selects_it(dock):
    dock.reveal_entity("e2", "Roys")
    wait_for(lambda: dock._refresh_worker is None and not getattr(dock, "_reveal_id", ""))
    tree = dock._panels["entities"].tree
    assert dock._current_view() == "entities" and dock.scope.currentData() == "" and dock.search.text() == "Roys"
    assert tree.currentItem() is not None and tree.currentItem().data(0, 0x0100)["artifact_id"] == "e2"
