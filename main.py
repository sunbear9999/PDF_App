# main.py
"""Entry point. Heavy imports wait until logging works, so a failed start leaves a trace."""
import os
import sys
import traceback

from core.utils import app_paths

WORKER_FLAG = "--run-pdf-worker"
SELF_CHECK_FLAG = "--self-check"
EDIT_HELP_FLAG = "--edit-help"          # a tool in the source folder; not part of the packaged app
DELETED_QT_OBJECT = ("wrapped C/C++ object", "Internal C++ object")     # how PySide words it
WINDOWS_APP_ID = "Papyrus.ResearchAssistant"


def _write_crash_log(text: str) -> str:
    import datetime
    try:
        path = os.path.join(app_paths.user_data_dir(), "crash.log")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"\n[{datetime.datetime.now().isoformat()}]\n{text}\n")
        return path
    except OSError:
        return ""


_error_box_open = False


def _error_box(summary: str, details: str) -> None:
    """One box at a time: an error that repeats must not bury the screen in windows."""
    global _error_box_open
    if _error_box_open:
        return
    _error_box_open = True
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication(sys.argv)
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle("Papyrus")
        box.setText(summary)
        box.setDetailedText(details)
        box.exec()
        del app
    except Exception:
        print(details, file=sys.stderr)
    finally:
        _error_box_open = False


def global_exception_handler(exc_type, exc_value, exc_traceback):
    """Log an unhandled exception and tell the user, instead of closing silently."""
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return
    text = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
    if issubclass(exc_type, RuntimeError) and any(words in str(exc_value) for words in DELETED_QT_OBJECT):
        print(f"[Error] Something still called a window that was already closed. Ignored, but it should be fixed:\n{text}", file=sys.stderr)
        return
    print(f"\n--- UNHANDLED EXCEPTION ---\n{text}", file=sys.stderr)
    path = _write_crash_log(text)
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is not None:
        saved = f"\n\nThe details were saved to:\n{path}" if path else ""
        _error_box(f"Something went wrong. Papyrus will try to continue.{saved}", text)


def _windows_identity() -> None:
    """Own taskbar group and icon instead of the Python interpreter's."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(WINDOWS_APP_ID)
    except Exception as exc:
        print(f"[Startup] Could not set the taskbar identity: {exc}")


def project_to_open(arguments: list) -> str:
    """The project file Papyrus was started with (a double-click in a file manager), as a full path, or ""."""
    for argument in arguments:
        if argument.lower().endswith(".pdfproj"):
            if argument.lower().startswith("file:"):
                from PySide6.QtCore import QUrl
                argument = QUrl(argument).toLocalFile()
            return os.path.abspath(argument)
    return ""


def run_app() -> int:
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    from core.version import __version__

    project = project_to_open(sys.argv[1:])     # before the folder changes: the path may be relative
    if app_paths.is_frozen():               # so file dialogs do not open in the program folder
        os.chdir(os.path.expanduser("~"))
    os.environ["QTWEBENGINE_DICTIONARIES_PATH"] = app_paths.resource("qtwebengine_dictionaries")
    _windows_identity()
    # Shares the OpenGL context between docks that hold web pages.
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    app.setApplicationName("Papyrus")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(QIcon(app_paths.resource("icon.png")))
    system_palette = app.palette()          # before Papyrus sets its own colours
    app.setStyle("Fusion")

    from gui.theme.fonts import install_fonts
    install_fonts(app)
    from gui.theme.theme import ThemeManager
    ThemeManager().start(app, QSettings("PDFMultitool", "Workspace"), system_palette)

    from core.papyrus_core import PapyrusCore
    from gui.main_window import MainWindow
    core = PapyrusCore(app_paths.user_data_dir())
    window = MainWindow(core, project)
    window.show()
    return app.exec()


def edit_help(arguments: list) -> int:
    import importlib
    if app_paths.is_frozen():
        print("The help editor only runs from the source folder.", file=sys.stderr)
        return 1
    try:                                # by name, so that the build does not follow it
        editor = importlib.import_module("tools.help_editor")
    except ModuleNotFoundError:
        print("The help editor is not in this copy of the source (tools/help_editor).", file=sys.stderr)
        return 1
    return editor.run(arguments)


def main() -> int:
    arguments = sys.argv[1:]
    if arguments[:1] == [WORKER_FLAG]:           # packaged app rendering a PDF in its own process
        sys.argv = [sys.argv[0], *arguments[1:]]
        from core.pdf_worker import main as render
        render()
        return 0
    from core.utils import log_setup
    try:
        log_setup.setup(app_paths.logs_dir())
    except OSError as exc:
        _error_box("Papyrus cannot write to its data folder, so it cannot start.\n\n"
                   f"{app_paths.user_data_dir()}", str(exc))
        return 1
    if arguments[:1] == [SELF_CHECK_FLAG]:
        from core.selfcheck import run_self_check
        return run_self_check(*arguments[1:3])
    sys.excepthook = global_exception_handler
    try:
        return edit_help(arguments[1:]) if arguments[:1] == [EDIT_HELP_FLAG] else run_app()
    except Exception:
        text = traceback.format_exc()
        print(text, file=sys.stderr)
        path = _write_crash_log(text)
        _error_box("Papyrus could not start.\n\nThe details were saved to:\n" + (path or "(not saved)"), text)
        return 1


if __name__ == "__main__":
    sys.exit(main())
