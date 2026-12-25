"""Use the slides window like a person would, in its own process. ``opendeck_run.py first|again|second <folder>``

``first`` makes a deck, exports and presents it, ``again`` is a later start of Papyrus and must find it,
``second`` is another window at the same time. Prints one line of JSON.
"""
import json
import os
import sys
import time

os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
from PySide6.QtCore import QCoreApplication, QEvent, QUrl  # noqa: E402
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

phase, folder = sys.argv[1:3]
app = QApplication(["papyrus-test"])

from gui.docks import opendeck_web, slideshow_dock  # noqa: E402

console, asked = [], []
opendeck_web.DeckPage.javaScriptConsoleMessage = lambda _page, _level, text, line, source: console.append(f"{text} ({source}:{line})")
opendeck_web.choose_target = lambda name: os.path.join(folder, name)
opendeck_web.QDesktopServices.openUrl = lambda url: asked.append(url.toString())
opendeck_web.QMessageBox.question = lambda *_a, **_k: asked.append(_a[2]) or QMessageBox.StandardButton.No


def wait(done, what, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if done():
            return
        time.sleep(0.01)
    raise SystemExit(f"timed out: {what}; console: {console[-5:]}")


def do(code, page=None):
    return js(f"(() => {{ {code}; return 1; }})()", page)


def js(code, page=None):
    result = []
    (page or tab.web_view.page()).runJavaScript(f"window.answer = null; window.answer = {code}; JSON.stringify(window.answer ?? null)", result.append)
    wait(lambda: result, code[:60])
    if not result[0]:
        raise SystemExit(f"script failed: {code[:80]}; console: {console[-3:]}")
    return json.loads(result[0])


def windows():
    return [w for w in app.topLevelWidgets() if isinstance(w, opendeck_web.DeckWindow) and w.isVisible()]


def look(page):
    """What a finished deck shows: slides, whether its fonts and icons are there, and every address in it."""
    wait(lambda: js("document.readyState === 'complete' && document.fonts.status === 'loaded'", page), "deck")
    return js("""(() => { const icon = document.querySelector('.fa-solid'); return {
        slides: document.querySelectorAll('.slide').length, text: document.body.innerText.includes('Prüfung 日本'),
        fonts: Array.from(document.fonts).filter(f => f.status === 'loaded').map(f => f.family.replace(/['"]/g, '')),
        icon: icon ? getComputedStyle(icon, '::before').fontFamily : '', flex: !!document.querySelector('.text-center'),
        grid: getComputedStyle(document.querySelector('.flex') || document.body).display,
        outside: performance.getEntriesByType('resource').map(r => r.name).filter(n => /^https?:/.test(n)) }; })()""", page)


tab = slideshow_dock.SlideshowTab(None)
tab.resize(1500, 950)
tab.show()
loaded = []
tab.web_view.loadFinished.connect(loaded.append)
wait(lambda: loaded, "OpenDeck")
wait(lambda: js("!!window.papyrusBridge"), "bridge")
out = {"kept": opendeck_web.shared_profile().is_kept}

if phase == "first":
    do("startAppFromLanding()")
    do("createNewProject()")
    wait(lambda: js("!!activeProjectId"), "new deck")
    for kind in ["intro", "split", "list", "res_title", "res_abstract", "res_methodology", "res_data", "res_citations",
                          "res_lit_review", "res_variables", "res_limits", "res_collaborators", "res_key_takeaway"]:
        do(f"addSlide('{kind}')")
    do("updateSlide('title', 'Prüfung 日本'); globalSettings.font = \"'Playfair Display', serif\"; applyGlobalSettings(); saveProjects()")
    out["slides"] = js("slides.length")
    out["editor_fonts"] = js("Array.from(document.fonts).filter(f => f.status === 'loaded').map(f => f.family)")
    do("exportPresentation()")
    do("exportOdeck(activeProjectId)")
    wait(lambda: len([n for n in os.listdir(folder) if n.endswith((".html", ".odeck"))]) == 2, "exports")
    do("presentInBrowser()")
    wait(windows, "presentation window")
    out["presented"] = look(windows()[0].page())
    do("openSpeakerView(); 1", windows()[0].page())
    wait(lambda: len(windows()) == 2, "speaker view")
    if len(sys.argv) > 3:
        time.sleep(1)
        wait(lambda: js("document.getAnimations().every(a => a.playState !== 'running')", windows()[0].page()), "animations")
        windows()[0].grab().save(sys.argv[3])
        tab.grab().save(sys.argv[3].replace(".png", "-editor.png"))
    for window in windows():
        window.close()
    do("const link = document.querySelector('a[target=_blank][href^=http]'); link.click()")
    wait(lambda: asked, "web link")
    do("deleteProject(activeProjectId, new Event('x'))")
    out["asked"] = asked
    do("""window.picture = 'waiting'; fetch('https://example.com/x').then(() => picture = 'reached', () => picture = 'refused');
          const img = new Image(); img.src = 'https://example.com/pixel.png'; document.body.appendChild(img)""")
    wait(lambda: js("picture") != "waiting", "blocked request")
    out["other_site"] = js("picture")
    guard = opendeck_web.shared_profile().guard
    photo, elsewhere = QUrl("https://picsum.photos/1000/600"), QUrl("https://example.com/")
    out["photo_before_click"] = guard.allows(photo)
    do("new Promise(r => papyrusBridge.allowOnlineImage(r))")
    wait(lambda: guard.allows(photo), "permission")
    out["other_site_after_click"] = guard.allows(elsewhere)
    out["private_file"] = guard.allows(QUrl.fromLocalFile(os.path.expanduser("~/.bashrc")))

    name = next(n for n in os.listdir(folder) if n.endswith(".html"))
    plain = QWebEngineProfile()
    view = QWebEngineView()
    view.setPage(QWebEnginePage(plain, view))
    done = []
    view.loadFinished.connect(done.append)
    view.resize(1280, 800)
    view.show()
    view.load(QUrl.fromLocalFile(os.path.join(folder, name)))
    wait(lambda: done, "exported file")
    out["exported"] = look(view.page())
    out["exported_bytes"] = os.path.getsize(os.path.join(folder, name))
    view.deleteLater()
else:
    out["decks"] = js("projects.map(p => [p.name, p.data.slides.length, p.data.globalSettings.font])")

out["errors"] = [text for text in console if ("Error" in text or "Refused" in text or "violat" in text.lower()) and "example.com" not in text]
if phase == "first" and len(sys.argv) > 4:
    print(json.dumps({"ready": True}), flush=True)
    sys.stdin.readline()                    # stay open while another window starts
tab.close()
tab.deleteLater()
for _ in range(3):
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
print(json.dumps(out, ensure_ascii=False), flush=True)
