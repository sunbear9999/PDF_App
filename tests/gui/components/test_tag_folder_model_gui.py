from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from core.events.event_bus import EventBus
from gui.components.document_explorer import DocumentExplorer
from gui.components.document_source_tree import tag_folder_icon
from gui.components.tag_tree import UNTAGGED_KEY, build_tag_folders


APP = QApplication.instance() or QApplication([])


LAW = {"id": 1, "name": "Law", "color": "#111111"}
TAX = {"id": 2, "name": "Tax", "color": "#222222"}
CRIMINAL = {"id": 3, "name": "Criminal", "color": "#333333"}


def test_tag_folders_infer_strict_subset_hierarchy_and_avoid_parent_duplicates():
    folders = build_tag_folders([
        {"path": "/tax.pdf", "title": "Tax", "tags": [LAW, TAX]},
        {"path": "/crime.pdf", "title": "Crime", "tags": [LAW, CRIMINAL]},
        {"path": "/general.pdf", "title": "General", "tags": [LAW]},
        {"path": "/none.pdf", "title": "None", "tags": []},
    ])
    law = next(folder for folder in folders if folder.key == LAW["id"])
    assert [source["path"] for source in law.sources] == ["/general.pdf"]
    assert {child.key for child in law.children} == {TAX["id"], CRIMINAL["id"]}
    assert {child.sources[0]["path"] for child in law.children} == {"/tax.pdf", "/crime.pdf"}
    untagged = next(folder for folder in folders if folder.key == UNTAGGED_KEY)
    assert [source["path"] for source in untagged.sources] == ["/none.pdf"]


def test_equal_tag_sets_remain_independent_roots():
    folders = build_tag_folders([
        {"path": "/both.pdf", "title": "Both", "tags": [LAW, TAX]},
    ])
    assert {folder.key for folder in folders} == {LAW["id"], TAX["id"]}


def test_explicit_parent_nests_equal_membership_tags():
    treaties = {"id": 4, "name": "Treaties", "color": "#00aa88", "parent_tag_id": LAW["id"]}
    folders = build_tag_folders(
        [{"path": "/both.pdf", "title": "Both", "tags": [LAW, treaties]}],
        [LAW, treaties],
    )
    assert [folder.key for folder in folders] == [LAW["id"]]
    assert [child.key for child in folders[0].children] == [treaties["id"]]
    assert folders[0].sources == []
    assert folders[0].children[0].sources[0]["path"] == "/both.pdf"


def test_folder_icon_uses_a_rendered_colored_pixmap():
    pixmap = tag_folder_icon("#16a085").pixmap(18, 16)
    assert not pixmap.isNull()
    assert pixmap.toImage().pixelColor(8, 10).name() == "#16a085"


def test_document_explorer_switches_between_flat_and_nested_tag_views():
    class Project:
        pdfs = []

        def __init__(self):
            self.metadata = {}

        def get_all_tags(self): return [LAW, {**TAX, "parent_tag_id": LAW["id"]}]
        def get_doc_tag_map(self): return {"/tax.pdf": [LAW, TAX], "/general.pdf": [LAW]}
        def list_sources(self): return [
            {"path": "/tax.pdf", "source_type": "pdf"},
            {"path": "/general.pdf", "source_type": "pdf"},
        ]
        def list_source_entities(self): return [
            SimpleNamespace(id="tax", origin_id="/tax.pdf", properties={"path": "/tax.pdf", "title": "Tax"}, state={}),
            SimpleNamespace(id="general", origin_id="/general.pdf", properties={"path": "/general.pdf", "title": "General"}, state={}),
        ]
        def set_metadata(self, key, value): self.metadata[key] = value
        def get_metadata(self, key, default=None): return self.metadata.get(key, default)

    project = Project()
    context = SimpleNamespace(project_manager=project, source_format_registry=None)
    explorer = DocumentExplorer(context)
    explorer.refresh_list()
    assert explorer.doc_list.topLevelItemCount() == 2
    explorer.tag_folder_toggle.setChecked(True)
    law = explorer.doc_list.topLevelItem(0)
    assert law.text(0) == "Law (2)"
    assert law.child(0).text(0) == "Tax (1)"
    assert not law.icon(0).isNull()
    assert law.child(0).child(0).data(explorer.PATH_ROLE) == "/tax.pdf"
    assert explorer.doc_list.itemWidget(law.child(0).child(0), 0) is None
    direct_paths = {
        law.child(index).data(explorer.PATH_ROLE)
        for index in range(law.childCount())
        if law.child(index).data(explorer.ITEM_KIND_ROLE) == "source"
    }
    assert direct_paths == {"/general.pdf"}
    explorer.close()
