import threading
from types import SimpleNamespace

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from core.events.event_bus import EventBus
from gui.components.document_explorer import DocumentExplorer


APP = QApplication.instance() or QApplication([])


def _wait_for(predicate):
    loop, poll, timeout = QEventLoop(), QTimer(), QTimer()
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    poll.start(5)
    timeout.start(3000)
    loop.exec()
    assert predicate()


def test_source_database_removal_runs_off_the_qt_thread(monkeypatch):
    main_thread = threading.get_ident()

    class Project:
        pdfs = ["/project/law.pdf"]

        def __init__(self):
            self.prepared = []
            self.removal_thread = None

        def prepare_source_removal(self, path):
            self.prepared.append(path)
            self.pdfs.remove(path)

        def remove_source_data(self, path, source_id):
            self.removal_thread = threading.get_ident()
            return path == "/project/law.pdf" and source_id == "source:law"

    project = Project()
    explorer = DocumentExplorer(SimpleNamespace(
        project_manager=project, source_format_registry=None, viewer=None,
    ))
    explorer.bus = EventBus()
    removed = []
    explorer.bus.source_removed.connect(lambda _event, payload: removed.append(payload))
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    explorer._remove_pdf(
        "/project/law.pdf", source_id="source:law", source_type="pdf"
    )
    _wait_for(lambda: not explorer._remove_workers)

    assert project.prepared == ["/project/law.pdf"]
    assert project.removal_thread != main_thread
    assert removed and removed[0].source_id == "source:law"
    explorer.close()
