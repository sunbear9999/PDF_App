"""Opens the real window at 960x493 (a 1920x1080 laptop at 200%, less the taskbar) and checks that nothing
is cut off. Run by tests/gui/test_docks_fit_small_screens.py in its own process and home folder."""
import os
import sys
import tempfile
import time

from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QMessageBox

import main

SHOTS = sys.argv[1] if len(sys.argv) > 1 else ""
SIZES = ((960, 493), (1280, 720))
WEB_PAGES = ("essays",)  # needs a web engine
DIALOGS = ("open_about", "open_diagnostics")
sys.argv = sys.argv[:1]
problems = []
QMessageBox.critical = lambda *a, **k: problems.append(f"error box: {a[1:]}")


def pump(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(.005)


def cut(root):
    """Controls whose left or right edge is hidden, and buttons too narrow for an un-shortened name."""
    for widget in root.findChildren(QAbstractButton) + root.findChildren(QComboBox):
        shown = widget.visibleRegion().boundingRect()
        if not widget.isVisible() or shown.isEmpty():
            continue
        fitted = getattr(widget, "_papyrus_fit", None) or getattr(widget, "_hover_expand", None)
        text = widget.currentText() if isinstance(widget, QComboBox) else widget.text()
        if shown.width() < widget.width() - 4:
            yield f"{text or widget.accessibleName()!r} is cut by an edge"
        elif text and len(text) > 3 and fitted is None and type(widget).__name__ in ("QPushButton", "QToolButton") \
                and widget.width() < widget.fontMetrics().horizontalAdvance(text):
            yield f"{text!r} is too narrow and not shortened"


def check(app, window):
    window.core.project_manager.create_project(os.path.join(tempfile.mkdtemp(), "Demo.pdfproj"))
    for width, height in SIZES:
        window.resize(width, height)
        pump(app, .3)
        if (window.width(), window.height()) != (width, height):
            problems.append(f"the window refuses {width}x{height}: {window.size().toTuple()}")
        problems.extend(f"{width}: toolbar: {item}" for item in cut(window.top_toolbar))
        for dock_id in window.dock_manager.registry:
            if dock_id in WEB_PAGES:
                continue
            if dock_id == "intelligence":
                button = window.top_toolbar.btn_intelligence
                assert button.isVisible() and not button.visibleRegion().isEmpty()
                assert all(a.text() != "Intelligence" for a in window.top_toolbar.btn_other_tools.menu().actions())
                button.click()
                dock, = window.dock_manager.get_instances(dock_id)
            else:
                dock = window.dock_manager.spawn(dock_id)
            pump(app, .25)
            problems.extend(f"{width}: {dock_id} ({dock.width()} wide): {item}" for item in cut(dock))
            if SHOTS:
                window.grab().save(os.path.join(SHOTS, f"{width}_{dock_id}.png"))
            if dock_id != "workspaces":
                dock.close()
    from gui.components.dialogs import about_dialog
    for name in DIALOGS:
        dialog = getattr(about_dialog, name)(window.app_context, window)
        pump(app, .2)
        problems.extend(f"{name}: {item}" for item in cut(dialog))
        if SHOTS:
            dialog.grab().save(os.path.join(SHOTS, name + ".png"))
        dialog.close()


def run(app):
    from gui.main_window import MainWindow
    window = next(widget for widget in app.topLevelWidgets() if isinstance(widget, MainWindow))
    pump(app, .6)
    check(app, window)
    window.close()
    pump(app, .1)
    print("\n".join(problems) or "PASSED", flush=True)
    return 1 if problems else 0


QApplication.exec = lambda *_: run(QApplication.instance())
sys.exit(main.run_app())
