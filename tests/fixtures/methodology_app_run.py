"""The Methodology Library in the real main window, with a scripted model. Run by
tests/gui/test_methodology_app.py in its own process and home folder: ``python … <home>``."""
import json
import os
import sys
import time
import traceback
from unittest.mock import patch

from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QUrl
from PySide6.QtWidgets import QApplication, QWidget

from tests import methodology_helpers as h

HOME = sys.argv[1]
SHOTS = sys.argv[2] if len(sys.argv) > 2 else ""
errors, notes, model_calls = [], [], []
PLAN = {"needs_methodology": True, "task": "Compare cases", "stages": ["research_design"],
        "searches": ["comparing cases in research design", "sampling strategy", "triangulation of evidence"]}
ANSWER = "# Plan\n\nDefine **benefit** first [M1], and compare pauses [M2][M99]. See [web](https://example.org)."


def pump(done, seconds=30):
    end = time.time() + seconds
    while not done() and time.time() < end:
        app.processEvents()
        time.sleep(.01)
    return done()


def rest(seconds=.3):
    pump(lambda: False, seconds)


def shot(widget, name):
    if SHOTS:
        widget.grab().save(os.path.join(SHOTS, name + ".png"))


def check(name, value):
    print(("ok   " if value else "FAIL ") + name, flush=True)
    if not value:
        errors.append(name)


class Strays(QObject):
    """Notes any window that appears without being a dialog or the main window."""
    seen = set()

    def eventFilter(self, item, event):
        if event.type() == QEvent.Type.Show and isinstance(item, QWidget) and item.isWindow() \
                and type(item).__module__.startswith("gui.components.methodology"):
            self.seen.add(type(item).__name__)
        return False


def generate(_provider, prompt=None, system=None, model=None, **options):
    model_calls.append(system)
    if "plan searches" in system:
        return json.dumps(PLAN)
    for word in ANSWER.split(" "):
        options["stream_callback"](word + " ")
    return ANSWER


def answers(tab):
    from gui.docks.unified_research.components.chat_streamer import ChatMessageWidget
    return [m for m in tab.findChildren(ChatMessageWidget) if hasattr(m, "_methodology_sources")]


def brainstorm(window):
    from gui.docks.unified_research.tabs.brainstorm_tab import BrainstormTab
    tab = BrainstormTab(window.app_context)
    tab.resize(700, 900)
    tab.show()
    tab.methodology_bar.reload()
    pump(tab.methodology_bar.grounded, 8)
    return tab


def check_bar(tab):
    bar, mode = tab.methodology_bar, tab.combo_mode
    check("guidance is on by default, evidence off", bar.grounded() and not bar.evidence.isChecked())
    mode.setCurrentIndex(2)
    check("strict evidence mode excludes guidance", not bar.grounded() and not bar.grounding.isEnabled())
    mode.setCurrentIndex(1)
    check("RAG mode brings project evidence", bar.grounded() and bar.evidence.isChecked())
    mode.setCurrentIndex(0)


def check_answer(window, tab):
    tab.input_field.setPlainText("If the US paused AI, would China benefit?")
    tab._send_message()
    check("a grounded answer arrives", pump(lambda: answers(tab), 60))
    rest(1)
    message = answers(tab)[0]
    sources = message._methodology_sources
    ours = [s for s in model_calls if "plan searches" in s or "<passage>" in s]
    print([s[:90] for s in model_calls])
    check("two model calls for the answer", len(ours) == 2)
    text = message.main_browser.toMarkdown()
    check("supplied ids are links, invented ones are gone", "papyrus-cite:M1" in text and "M99" not in text)
    check("cited and supplied are counted apart", "2 cited" in sources.toggle.text() and "more supplied" in sources.toggle.text())
    message.main_browser.anchorClicked.emit(QUrl("papyrus-cite:M1"))
    check("clicking an id opens its card", not sources.cards["M1"].body.isHidden())
    rest()
    shot(tab, "answer")
    sources.opener.open_card(sources.cards["M1"].card)
    viewer = window.viewer._viewers["epub"]
    check("the passage is highlighted in the book", pump(lambda: len(viewer.browser.extraSelections()) > 0, 20))
    selected = "".join(s.cursor.selectedText() for s in viewer.browser.extraSelections())
    squeeze = lambda value: "".join(value.replace("\u2029", " ").split())
    check("the highlight is the exact passage", squeeze(selected) == squeeze(sources.cards["M1"].card["text"]))
    shot(window, "epub")


def check_history(window):
    again = brainstorm(window)
    again.load_paged_history()
    check("a reopened conversation keeps its sources", pump(lambda: answers(again), 10))
    check("... and its links", "papyrus-cite:M1" in answers(again)[0].main_browser.toMarkdown())
    again.close()


def check_library(window, service):
    from gui.components.methodology import commands
    commands.open_library(window.app_context, window)
    commands.open_library(window.app_context, window)
    rest(.5)
    found = [x for x in app.topLevelWidgets() if type(x).__name__ == "MethodologyLibraryDialog"]
    check("the library opens once", len(found) == 1)
    dialog = found[0]

    def settle(seconds=40):
        rest()
        pump(lambda: not service.tasks.jobs.busy and not dialog.runner.busy, seconds)
        rest()
    folder = os.path.join(HOME, "in")
    os.makedirs(folder)
    guide = h.write_pdf(os.path.join(folder, "guide.pdf"), [h.INTERVIEWS * 8, h.SAMPLING * 8])
    broken = os.path.join(folder, "broken.pdf")
    with open(broken, "w") as handle:
        handle.write("x")
    service.tasks.import_files([guide, broken])
    settle()
    check("one file added, the broken one explained", "Added “guide”" in notes[-1] and "damaged" in notes[-1] and HOME not in notes[-1])
    dialog.documents.find.setText("purposive saturation")
    settle()
    dialog.documents.results.setCurrentRow(0)
    first = dialog.documents.results.item(0)
    check("search inside the library", first is not None and first.text().startswith("guide · p. 2"))
    shot(dialog, "search")
    dialog.documents._open_result(first)
    pdf = window.viewer.pdf_viewer
    check("a PDF opened by a citation shows the highlight", pump(lambda: len(pdf.search_highlight_items) > 0, 20))
    rest(.6)
    shot(window, "pdf")
    source_id = first.data(Qt.ItemDataRole.UserRole)["source"]["id"]
    check_profiles(window, service, dialog, settle, source_id, folder)
    dialog.resize(dialog.minimumSize())
    dialog.tabs.setCurrentWidget(dialog.profiles)
    rest()
    shot(dialog, "smallest")
    dialog.close()
    rest(.5)
    before = len(errors)
    service.tasks.jobs.succeeded.emit("start_up", {})        # a job that ends after the window was closed
    service.tasks.jobs.cancelled.emit("meaning")
    rest()
    check("a job may finish after the library was closed", len(errors) == before)
    check_save_button(window)


def check_save_button(window):
    from gui.icons import icon_name
    window._show_save_indicator()
    window._show_save_indicator()                            # saved twice within the message's two seconds
    check("saving is confirmed on the button", window.btn_save.text() == "Saved!")
    pump(lambda: window.btn_save.text() == "", 5)
    rest(.3)
    check("the save button gets its icon back", icon_name(window.btn_save) == "save" and window.btn_save.text() == "")


def check_profiles(window, service, dialog, settle, source_id, folder):
    from gui.components.methodology import pack_actions
    dialog.edits.submit("create", name="Fieldwork", source_ids=[source_id])
    settle()
    profile = next(p for p in service.profiles.list() if p["name"] == "Fieldwork")
    dialog.show_place(tab="profiles", profile_id=profile["id"])
    settle()
    check("the new profile is shown", (dialog.profiles.current() or {}).get("name") == "Fieldwork")
    shot(dialog, "profile")
    asked = []

    def agree(rights):
        asked.append(rights.list.count())
        ok = rights.buttons.button(rights.buttons.StandardButton.Ok)
        rights.list.item(0).setCheckState(Qt.CheckState.Checked)
        asked.append(ok.isEnabled())
        rights.confirm.setChecked(True)
        asked.append(ok.isEnabled())
        return 1
    with patch.object(pack_actions, "exec_as_modal", agree), patch.object(
            pack_actions.QFileDialog, "getSaveFileName", lambda *a, **k: (os.path.join(folder, "f"), "")):
        said = pack_actions.export_profiles(window.app_context, [profile["id"]], "Fieldwork", dialog)
    check("sharing a file needs the rights statement", asked == [1, False, True] and said.startswith("Saved"))
    service.profiles.delete(profile["id"])
    with patch.object(pack_actions.QFileDialog, "getOpenFileName", lambda *a, **k: (os.path.join(folder, "f.ppack"), "")):
        said = pack_actions.import_profiles(window.app_context, dialog)
    check("the pack brings the profile back", said == "Imported 1 profile(s)." and service.profiles.get(profile["id"])["usable"])
    settle()


def main():
    from core.papyrus_core import PapyrusCore
    from gui.main_window import MainWindow
    from gui.theme.theme import ThemeManager
    QSettings("PDFMultitool", "Workspace").setValue("show_help_on_startup", False)
    core = PapyrusCore(os.path.join(HOME, ".papyrus_data"))
    core.model_role_service.set_role("main_answer_model", "scripted")
    themes = ThemeManager()
    themes.apply_global_style(app)
    emit = core.notification_service._emit
    core.notification_service._emit = lambda item: (notes.append(item.message), emit(item))
    window = MainWindow(core)
    window.resize(1500, 950)
    window.show()
    service = core.methodology_service
    ready = lambda: sum(s["status"] == "ready" for s in service.library.sources()) == 3 and not service.tasks.jobs.busy
    check("the included books are ready after start-up", pump(ready, 40))
    core.project_manager.create_project(os.path.join(HOME, "project"))
    type(core.llm_manager._provider).generate = generate
    tab = brainstorm(window)
    check_bar(tab)
    check_answer(window, tab)
    check_history(window)
    check_library(window, service)
    check("no stray windows", strays.seen <= {"MethodologyLibraryDialog"})
    tab.close()
    window.close()
    rest(.5)
    check("no unhandled errors", not [e for e in errors if e.startswith("raised")])


app = QApplication([])
strays = Strays()
app.installEventFilter(strays)
sys.excepthook = lambda kind, value, trace: (errors.append(f"raised {value}"), traceback.print_exception(kind, value, trace))
try:
    main()
except BaseException:
    traceback.print_exc()
    errors.append("raised")
print("FAILED" if errors else "PASSED", errors, flush=True)
os._exit(1 if errors else 0)          # the app's helper threads are not part of this check
