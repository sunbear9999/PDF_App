from types import SimpleNamespace
from unittest.mock import Mock, call

from core.services.document.document_app_service import DocumentAppService


def test_import_assigns_every_selected_tag_to_each_added_source(monkeypatch):
    manager = Mock()
    manager.project_filepath = "/tmp/project.pdfproj"
    manager.detect_source_type.return_value = "pdf"
    manager.add_source.return_value = True
    manager.get_source_entity_by_path.side_effect = lambda path: SimpleNamespace(id=f"id:{path}")
    service = DocumentAppService(manager)
    monkeypatch.setattr(service, "_open_source", Mock())
    service._add_sources(
        ["/tmp/law-a.pdf", "/tmp/law-b.pdf"],
        {"processing_selection": {"tag_ids": [3, 7, 3]}},
    )
    assert manager.assign_tag_to_docs.call_args_list == [
        call(["/tmp/law-a.pdf", "/tmp/law-b.pdf"], 3),
        call(["/tmp/law-a.pdf", "/tmp/law-b.pdf"], 7),
    ]
    service.bus.document_action_requested.disconnect(service._handle_intent)
    service.bus.source_action_requested.disconnect(service._handle_source_intent)


def test_import_without_tag_selection_preserves_existing_flow(monkeypatch):
    manager = Mock(project_filepath="/tmp/project.pdfproj")
    manager.detect_source_type.return_value = "pdf"
    manager.add_source.return_value = True
    manager.get_source_entity_by_path.return_value = SimpleNamespace(id="source")
    service = DocumentAppService(manager)
    monkeypatch.setattr(service, "_open_source", Mock())
    service._add_sources(["/tmp/plain.pdf"], {"processing_selection": {}})
    manager.assign_tag_to_docs.assert_not_called()
    service.bus.document_action_requested.disconnect(service._handle_intent)
    service.bus.source_action_requested.disconnect(service._handle_source_intent)
