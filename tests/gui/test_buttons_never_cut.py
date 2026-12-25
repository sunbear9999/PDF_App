"""Buttons, drop-downs, tick boxes and tabs: whole when there is room, shortened cleanly and named on hover when not."""
import pytest
from PySide6.QtCore import QEvent, QPointF, QSize
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLineEdit, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from gui.components.flow_layout import FlowLayout
from gui.icons import with_icon
from gui.utils import hover_label
from gui.utils.button_fit import keep_buttons_whole
from gui.utils.window_fit import CurrentPageStack, fit_to_screen


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app):
    widget = QWidget()
    yield widget
    widget.close()


def _enter(widget):
    QApplication.sendEvent(widget, QEnterEvent(QPointF(1, 1), QPointF(1, 1), QPointF(1, 1)))


def _show(app, window, width):
    window.resize(width, 60)
    window.show()
    for _ in range(4):
        app.processEvents()


def _row(window, *buttons):
    layout = QHBoxLayout(window)
    layout.setContentsMargins(4, 4, 4, 4)
    for button in buttons:
        layout.addWidget(button)
    keep_buttons_whole(window)


def test_full_size_when_there_is_room(app, window):
    button = QPushButton("Refresh Visible")
    _row(window, button)
    _show(app, window, 400)
    assert button.width() >= button.sizeHint().width() and not button._papyrus_fit.is_short()
    _enter(button)
    pill = getattr(window, "_toolbar_hover_pill", None)
    assert pill is None or not pill.isVisible()


def test_narrow_row_stays_inside_and_hover_shows_the_name(app, window):
    buttons = [QPushButton("Refresh Visible"), with_icon(QPushButton("Earnings Triage"), "refresh"), QCheckBox("Ignore accents and case")]
    _row(window, *buttons)
    _show(app, window, 230)
    for button in buttons:
        assert button.geometry().right() < window.width()
        assert button._papyrus_fit.is_short()
        _enter(button)
        pill = window._toolbar_hover_pill
        assert pill.isVisible() and pill.text() == button.text()          # the button keeps its real text
        assert 0 <= pill.x() and pill.geometry().right() < window.width()
        QApplication.sendEvent(button, QEvent(QEvent.Type.Leave))
        assert not pill.isVisible()


def test_shortened_button_is_not_drawn_with_the_cut_text(app, window):
    long, short = QPushButton("Refresh Visible Positions"), QPushButton("Refresh Visible Positions")
    _row(window, long)
    _show(app, window, 90)
    fitted = long.grab().toImage()
    long.removeEventFilter(long._papyrus_fit)
    assert fitted != long.grab().toImage()
    short.deleteLater()


def test_button_added_later_is_covered(app, window):
    _row(window)
    _show(app, window, 90)
    window.setFixedWidth(90)                    # like a dock: it does not grow with its contents
    late = QPushButton("A button that arrives later")
    window.layout().addWidget(late)
    for _ in range(4):
        app.processEvents()
    assert late._papyrus_fit.is_short() and late.width() <= 90


def test_button_partly_outside_a_scroll_area_is_named(app, window):
    area, content = QScrollArea(), QWidget()
    content.setFixedSize(400, 30)
    button = QPushButton("Backfill", content)
    button.setGeometry(150, 0, 100, 28)
    area.setWidget(content)
    QVBoxLayout(window).addWidget(area)
    keep_buttons_whole(window)
    _show(app, window, 220)
    window.resize(220, 90)
    app.processEvents()
    _enter(button)
    assert window._toolbar_hover_pill.isVisible() and window._toolbar_hover_pill.text() == "Backfill"


def test_hover_label_survives_a_deleted_widget(app, window):
    button = QPushButton("Going away", window)
    _show(app, window, 200)
    hover_label.show_label(button, "Going away")
    window._toolbar_hover_pill.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    hover_label.hide_label(button)                                         # must not raise


def test_drop_down_shows_its_full_choice(app, window):
    combo = QComboBox()
    combo.addItem("A very long dataset name that cannot fit")
    _row(window, combo)
    _show(app, window, 110)
    _enter(combo)
    assert window._toolbar_hover_pill.text() == combo.currentText()


def test_flow_row_wraps_and_fills(app, window):
    layout = FlowLayout(window, spacing=4)
    entry, buttons = QLineEdit(), [QPushButton(f"Button number {i}") for i in range(4)]
    layout.addWidget(entry, 1)
    layout.addStretch()
    for button in buttons:
        layout.addWidget(button)
    _show(app, window, 700)
    assert len({b.y() for b in buttons}) == 1
    wide = entry.width()
    window.resize(260, 200)
    app.processEvents()
    assert len({b.y() for b in buttons}) > 1
    assert all(b.geometry().right() <= 260 and b.width() >= b.sizeHint().width() for b in buttons)
    assert wide > entry.sizeHint().width()


def test_dialog_is_capped_and_keeps_its_buttons_in_view(app):
    dialog = QDialog()
    layout = QVBoxLayout(dialog)
    for _ in range(30):
        layout.addWidget(QLineEdit())
    save = QPushButton("Save")
    layout.addWidget(save)
    dialog.setMinimumSize(1050, 900)
    fit_to_screen(dialog, QSize(944, 445)).show()
    app.processEvents()
    assert dialog.width() <= 944 and dialog.height() <= 445
    assert dialog.rect().contains(save.mapTo(dialog, save.rect().bottomRight()))
    dialog.close()


def test_stack_is_as_small_as_its_visible_page(app):
    stack, small, large = CurrentPageStack(), QWidget(), QWidget()
    small.setMinimumSize(100, 50)
    large.setMinimumSize(600, 400)
    stack.addWidget(small)
    stack.addWidget(large)
    assert stack.minimumSizeHint().width() == 100
    stack.setCurrentWidget(large)
    assert stack.minimumSizeHint().width() == 600
