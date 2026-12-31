"""The small note box: a viewport child that saves highlights at once and guards newer edits."""
import uuid

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QWidget

import gui.components.note_popover as popovers
from gui.components.note_popover import NotePopover, open_note_popover
from .test_reference_notes import service
from .test_reference_notes_gui import APP, ctx, wait_for
from .test_selection_notes import pdf_selection


def _host():
    host = QWidget()
    host.resize(700, 500)
    host.show()
    return host


def _idle(popover):
    wait_for(lambda: not popover.queue and popover.running is None and not popover.runner.busy)


def _key(widget, key, modifiers=Qt.KeyboardModifier.NoModifier):
    APP.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, key, modifiers))


def _press_outside(host):
    point = QPointF(650, 480)
    APP.sendEvent(host, QMouseEvent(QEvent.Type.MouseButtonPress, point, host.mapToGlobal(point),
                                    Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))


def _type(popover, text):
    popover.edit.setPlainText(text)


def _new_note(service, body=''):
    return service.save_selection(pdf_selection(service), body, expected_project=service.project_identity,
                                  request_id=str(uuid.uuid4()))['highlight_id']


def test_new_highlight_saves_at_once_in_a_child_box_and_enter_saves_the_note(ctx, service, monkeypatch):
    shown = []
    original = QWidget.setVisible
    host = _host()
    monkeypatch.setattr(QWidget, 'setVisible', lambda w, v: (shown.append(type(w).__name__) if v and w.isWindow() else None, original(w, v))[1])
    try:
        popover = open_note_popover(ctx, host, selection=pdf_selection(service), anchor=QRect(40, 40, 120, 14))
        assert isinstance(popover, NotePopover) and popover.parent() is host and not popover.isWindow()
        assert popover.edit.placeholderText() == 'Type your note here'
        _idle(popover)
        assert shown == []
        highlights = service.project_manager.get_highlights()
        assert list(highlights) == [popover.current_id]
        assert popover.geometry().top() >= 40 + 14  # below the highlight
        _type(popover, 'First thought')
        assert popover.dirty and popover.save_btn.isEnabled()
        _key(popover.edit, Qt.Key.Key_Return)
        _idle(popover)
        assert service.note_snapshot(popover.current_id)['content'] == 'First thought'
        assert not popover.dirty and popover.isVisible()
    finally:
        host.close()


def test_shift_enter_adds_a_line_and_esc_discards_typed_text(ctx, service):
    host = _host()
    try:
        highlight_id = _new_note(service, 'kept')
        opened = NotePopover.opened
        popover = open_note_popover(ctx, host, highlight_ids=[highlight_id], anchor=QRect(20, 20, 50, 10))
        _idle(popover)
        assert popover.edit.toPlainText() == 'kept' and NotePopover.opened == opened + 1   # a tutorial step waits for it
        popover.edit.moveCursor(popover.edit.textCursor().MoveOperation.End)
        _key(popover.edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        assert popover.edit.toPlainText() == 'kept\n' and popover.dirty
        _key(popover.edit, Qt.Key.Key_Escape)
        _idle(popover)
        assert not popover.isVisible()
        assert service.note_snapshot(highlight_id)['content'] == 'kept'
        assert service.project_manager.get_highlight(highlight_id)
    finally:
        host.close()


def test_click_outside_saves_typed_text_and_closes(ctx, service):
    host = _host()
    try:
        highlight_id = _new_note(service)
        popover = open_note_popover(ctx, host, highlight_ids=[highlight_id], anchor=QRect(20, 20, 50, 10))
        _idle(popover)
        _type(popover, 'saved on blur')
        _press_outside(host)
        assert not popover.isVisible()
        _idle(popover)
        assert service.note_snapshot(highlight_id)['content'] == 'saved on blur'
    finally:
        host.close()


def test_typing_during_a_save_is_never_overwritten(ctx, service):
    host = _host()
    try:
        highlight_id = _new_note(service)
        popover = open_note_popover(ctx, host, highlight_ids=[highlight_id], anchor=QRect(20, 20, 50, 10))
        _idle(popover)
        _type(popover, 'one')
        popover.save()
        _type(popover, 'one two')  # typed while the first save may still be running
        popover.save()
        _idle(popover)
        assert service.note_snapshot(highlight_id)['content'] == 'one two'
        assert popover.edit.toPlainText() == 'one two' and not popover.dirty
    finally:
        host.close()


def test_overlapping_notes_switch_and_save_the_one_being_left(ctx, service):
    host = _host()
    try:
        first, second = _new_note(service, 'A'), _new_note(service, 'B')
        popover = open_note_popover(ctx, host, highlight_ids=[first, second], anchor=QRect(20, 20, 50, 10))
        _idle(popover)
        assert popover.counter.text() == '1 of 2' and popover.edit.toPlainText() == 'A'
        _type(popover, 'A edited')
        popover.next()
        _idle(popover)
        assert popover.counter.text() == '2 of 2' and popover.edit.toPlainText() == 'B'
        assert service.note_snapshot(first)['content'] == 'A edited'
    finally:
        host.close()


def test_colour_and_delete_with_undo_notice(ctx, service, monkeypatch):
    notices = []
    monkeypatch.setattr(popovers, 'notify', lambda message, level='info', **kw: notices.append((message, kw)))
    host = _host()
    try:
        highlight_id = _new_note(service, 'note')
        popover = open_note_popover(ctx, host, highlight_ids=[highlight_id], anchor=QRect(20, 20, 50, 10))
        _idle(popover)
        popover.set_color('#3399ff')
        _idle(popover)
        assert service.note_snapshot(highlight_id)['color'] == '#3399ff'
        popover.delete()
        _idle(popover)
        assert service.project_manager.get_highlight(highlight_id) is None and not popover.isVisible()
        assert notices and notices[-1][0] == 'Highlight deleted.'
    finally:
        host.close()


def test_hits_at_returns_smallest_highlight_first():
    from types import SimpleNamespace
    from gui.components.project_highlight_layer import ProjectHighlightLayer
    layer = SimpleNamespace(hits={0: [{'highlight_id': 'LinkedNote|big', 'rects': [[0, 0, 100, 100]]},
                                      {'highlight_id': 'LinkedNote|small', 'rects': [[10, 10, 30, 20]]},
                                      {'highlight_id': 'LinkedNote|away', 'rects': [[200, 200, 210, 210]]}]})
    hits = ProjectHighlightLayer.hits_at(layer, 0, 15, 15)
    assert [h['highlight_id'] for h in hits] == ['LinkedNote|small', 'LinkedNote|big']
    assert ProjectHighlightLayer.hits_at(layer, 1, 15, 15) == []


def test_buttons_say_what_they_do_and_do_not_show_the_text_cursor(ctx, service):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QEnterEvent
    from PySide6.QtWidgets import QApplication, QToolButton, QToolTip
    host = _host()
    host.setCursor(Qt.CursorShape.IBeamCursor)                  # as over the text of a page
    try:
        popover = open_note_popover(ctx, host, highlight_ids=[_new_note(service, 'note')], anchor=QRect(20, 20, 50, 10))
        _idle(popover)
        assert popover.cursor().shape() == Qt.CursorShape.ArrowCursor
        assert popover.edit.viewport().cursor().shape() == Qt.CursorShape.IBeamCursor
        buttons = popover.findChildren(QToolButton)
        assert len(buttons) == 11
        for button in buttons:
            assert button.toolTip() and button.cursor().shape() == Qt.CursorShape.PointingHandCursor
        for button in (popover.board_btn, popover.save_btn):    # Save is off until something is typed
            QApplication.sendEvent(button, QEnterEvent(QPointF(3, 3), QPointF(3, 3), QPointF(3, 3)))
            button.hint_timer.timeout.emit()
            assert QToolTip.text() == button.toolTip()
            QApplication.sendEvent(button, QEvent(QEvent.Type.Leave))
            assert not button.hint_timer.isActive()
    finally:
        QToolTip.hideText()
        host.close()
