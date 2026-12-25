from types import SimpleNamespace
from threading import RLock
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt, QThread
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

from core.engine.process_manager import ProcessRegistry
from core.events.event_bus import EventBus
from core.services.document.video_transcription_service import VideoTranscriptionService
from gui.components import video_player
from gui.components import document_explorer
from gui.components.document_source_tree import DocumentTreeItem
from gui.components.audio_player import AudioPlayer
from gui.components.media_export_actions import ACTION_ID, ACTION_LABEL
from gui.registry.action_spec import ActionRegistry, ActionSpec
from gui.registry.context_menu_registry import ContextMenuRegistry


@pytest.fixture
def player(monkeypatch, request):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(video_player, "QMediaPlayer", None)
    actions = ActionRegistry()
    ctx = SimpleNamespace(
        bus=EventBus.get_instance(), action_registry=actions,
        context_menu_registry=ContextMenuRegistry(actions), process_registry=ProcessRegistry(),
        video_transcription_service=VideoTranscriptionService(Mock()),
        dialog_manager=Mock(), keybinding_registry=Mock(),
    )
    mode = getattr(request, "param", "video")
    keys = ctx.keybinding_registry
    if mode.startswith("late_"):
        ctx.action_registry = ctx.context_menu_registry = ctx.keybinding_registry = None
    cls = AudioPlayer if mode.endswith("audio") else video_player.VideoPlayer
    viewer = cls(ctx)
    if mode.startswith("late_"):
        ctx.action_registry = actions
        ctx.context_menu_registry = ContextMenuRegistry(actions)
        ctx.keybinding_registry = keys
    viewer.load_video("/tmp/source.mp3", "source", transcript={"status": "completed", "segments": [
        {"start": 0.25, "end": 1.5, "text": "An exported café transcript."},
    ]})
    yield viewer, ctx
    viewer.export_actions.cancel()
    for worker in list(viewer.export_actions._workers):
        worker.wait(3000)
    app.processEvents()
    viewer.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("player", ["video", "audio", "late_video", "late_audio"], indirect=True)
def test_right_click_save_asks_format_and_exports_in_background(player, tmp_path):
    viewer, ctx = player
    menu = viewer.export_actions.build_menu(viewer)
    action = next(action for action in menu.actions() if action.text() == ACTION_LABEL)
    assert action.isEnabled()
    action.trigger()
    dialog = viewer.export_actions._dialog
    ctx.dialog_manager.show_instance.assert_called_once_with(dialog)
    assert len(dialog.nameFilters()) == 4
    expected_suffix = ".mka" if viewer.source_type == "audio" else ".mkv"
    assert dialog.selectedFiles()[0].endswith(expected_suffix)
    label = "Plain text transcript (*.txt)"
    dialog.selectNameFilter(label)
    dialog.filterSelected.emit(label)
    assert dialog.selectedFiles()[0].endswith(".txt")
    target = tmp_path / "saved.txt"
    dialog.selectFile(str(target))
    dialog.accept()
    for _ in range(300):
        QApplication.processEvents()
        if not viewer.export_actions._workers:
            break
        QTest.qWait(10)
    assert not viewer.export_actions._workers
    assert not ctx.process_registry.express_jobs
    assert target.read_text() == "An exported café transcript.\n"
    assert "Saved:" in viewer.status_label.text()
    ctx.keybinding_registry.bind.assert_any_call(ACTION_ID, viewer.export_actions.save, viewer,
                                                 Qt.ShortcutContext.WidgetWithChildrenShortcut)


def test_empty_transcript_disables_export_and_plugins_extend_menu(player):
    viewer, ctx = player
    viewer.segments = []
    ctx.action_registry.register(ActionSpec("plugin.export", "Plugin action",
                                           mounts=["context_menu:media_player"]))
    menu = viewer.export_actions.build_menu(viewer)
    actions = {action.text(): action for action in menu.actions()}
    assert not actions[ACTION_LABEL].isEnabled()
    assert actions["Plugin action"].isEnabled()


def test_cancel_queued_export_releases_worker_without_writing(player, tmp_path):
    viewer, ctx = player
    ctx.process_registry.express_limit = lambda: 1
    ctx.process_registry.express_jobs.append(SimpleNamespace(id="occupied"))
    viewer.export_actions.save()
    dialog = viewer.export_actions._dialog
    dialog.selectNameFilter("Plain text transcript (*.txt)")
    target = tmp_path / "cancelled.txt"
    dialog.selectFile(str(target))
    dialog.accept()
    assert len(ctx.process_registry.express_waiting) == 1
    viewer.export_actions.cancel()
    assert not viewer.export_actions._workers
    assert not ctx.process_registry.express_waiting
    assert not target.exists()


@pytest.mark.parametrize("player", ["video", "audio", "late_video", "late_audio"], indirect=True)
def test_viewer_context_menu_and_project_close_cancel_dialog(player):
    viewer, ctx = player
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(10, 10), QPoint(10, 10))
    QApplication.sendEvent(viewer, event)
    menu = next(menu for menu in viewer.findChildren(QMenu) if menu.isVisible())
    assert menu.actions()[0].text() == ACTION_LABEL
    menu.close()
    viewer.export_actions.save()
    viewer.export_actions.cancel()
    assert viewer.export_actions._dialog is None


@pytest.mark.parametrize("source_type", ["video", "audio"])
def test_explorer_right_click_exports_selected_saved_transcript(player, tmp_path, monkeypatch, source_type):
    viewer, ctx = player
    path = str(tmp_path / "other-source.mp4")
    pm = ctx.video_transcription_service.pm
    pm.db_lock = RLock()
    pm.get_source_path.return_value = path
    def read_transcript(source_id):
        assert source_id == "other-source"
        assert QThread.currentThread() != QApplication.instance().thread()
        return {"segments": [{"start": 0, "end": 1, "text": "Saved source B transcript"}]}
    pm.get_video_transcript.side_effect = read_transcript
    ctx.project_manager = pm
    explorer = document_explorer.DocumentExplorer(ctx)
    item = DocumentTreeItem(explorer.doc_list, ["Source B"])
    item.setData(explorer.ITEM_KIND_ROLE, "source")
    item.setData(explorer.SOURCE_ID_ROLE, "other-source")
    item.setData(explorer.PATH_ROLE, path)
    item.setData(explorer.SOURCE_TYPE_ROLE, source_type)
    item.setSelected(True)
    class ChoosingMenu(QMenu):
        def exec(self, _pos):
            action = next(action for action in self.actions() if action.text() == ACTION_LABEL)
            action.trigger()
            return action
    monkeypatch.setattr(document_explorer, "QMenu", ChoosingMenu)
    explorer._on_context_menu(explorer.doc_list.visualItemRect(item).center())
    dialog = explorer.export_actions._dialog
    assert dialog is not None
    target = tmp_path / "source-b.txt"
    dialog.selectNameFilter("Plain text transcript (*.txt)")
    dialog.selectFile(str(target))
    dialog.accept()
    for _ in range(300):
        QApplication.processEvents()
        if not explorer.export_actions._workers:
            break
        QTest.qWait(10)
    assert not explorer.export_actions._workers
    assert target.read_text() == "Saved source B transcript\n"
    assert viewer.source_id == "source"
    explorer.deleteLater()
