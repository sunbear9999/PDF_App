"""The web page around OpenDeck: kept on this computer, offline, with its windows and files handled by Papyrus."""
from __future__ import annotations

import os
import time
from typing import Any, Optional

from PySide6.QtCore import QLockFile, QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWebEngineCore import (QWebEngineDownloadRequest, QWebEnginePage, QWebEngineProfile, QWebEngineSettings,
                                     QWebEngineUrlRequestInterceptor)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox, QWidget

from core.services.notifications import notify
from core.utils import app_paths

FOLDER = "opendeck"
IMAGE_HOSTS = {"picsum.photos", "fastly.picsum.photos"}
IMAGE_SECONDS = 30
INNER_SCHEMES = {"data", "blob", "qrc", "about", "devtools", "chrome-extension"}


class RequestGuard(QWebEngineUrlRequestInterceptor):
    """Lets the page read its own folder and nothing else. A click on "Random photo (online)" opens
    the photo service for a moment."""

    def __init__(self, folder: str, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._folder = os.path.normcase(os.path.realpath(folder)) + os.sep
        self._images_until = 0.0
        self.blocked: list[str] = []

    def allow_image(self) -> None:
        self._images_until = time.monotonic() + IMAGE_SECONDS

    def allows(self, url: QUrl) -> bool:
        if url.scheme() in INNER_SCHEMES:
            return True
        if url.isLocalFile():
            return os.path.normcase(os.path.realpath(url.toLocalFile())).startswith(self._folder)
        return url.scheme() == "https" and url.host() in IMAGE_HOSTS and time.monotonic() < self._images_until

    def interceptRequest(self, info) -> None:
        url = info.requestUrl()
        if not self.allows(url):
            self.blocked = [*self.blocked[-19:], url.host() or url.scheme()]
            print(f"[OpenDeck] Blocked a request to {url.host() or 'a file outside its folder'}")
            info.block(True)


class DeckPage(QWebEnginePage):
    """Real questions and messages, extra windows for presenting, and web links in the user's browser."""

    def _window(self) -> Optional[QWidget]:
        view = QWebEngineView.forPage(self)
        return view.window() if view else None

    def javaScriptAlert(self, _origin, message) -> None:
        notify(message, "warning", title="Slides", key=f"slides.{message[:40]}")

    def javaScriptConfirm(self, _origin, message) -> bool:
        return QMessageBox.question(self._window(), "Slides", message) == QMessageBox.StandardButton.Yes

    def javaScriptPrompt(self, _origin, message, default):
        text, accepted = QInputDialog.getText(self._window(), "Slides", message, text=default)
        return accepted, text

    def acceptNavigationRequest(self, url, kind, is_main_frame) -> bool:
        if url.scheme() not in ("http", "https"):
            return True
        if is_main_frame:
            QDesktopServices.openUrl(url)
            view = QWebEngineView.forPage(self)
            if isinstance(view, DeckWindow) and not view.isVisible():
                QTimer.singleShot(0, view.deleteLater)          # not while the page is asking
        return False

    def createWindow(self, _kind) -> QWebEnginePage:
        view = DeckWindow(self.profile(), QWebEngineView.forPage(self))
        return view.page()


class DeckWindow(QWebEngineView):
    """A presentation or its speaker view."""

    def __init__(self, profile: QWebEngineProfile, opener: Optional[QWidget]) -> None:
        super().__init__(opener.window() if opener else None)
        self.setWindowFlag(Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setPage(DeckPage(profile, self))
        self.settings().setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True)
        self.titleChanged.connect(self.setWindowTitle)
        self.page().windowCloseRequested.connect(self.close)
        self.page().fullScreenRequested.connect(self._full_screen)
        self.resize(1280, 800)
        # A web link goes to the browser instead; only a page of our own is shown.
        self.urlChanged.connect(lambda url: self._show() if url.scheme() == "blob" else None)

    def _show(self) -> None:
        if not self.isVisible():
            from gui.utils.window_fit import available_size
            self.resize(self.size().boundedTo(available_size(self)))
            self.show()

    def _full_screen(self, request) -> None:
        request.accept()
        self.showFullScreen() if request.toggleOn() else self.showNormal()


class DeckProfile(QWebEngineProfile):
    """Keeps decks in the user's data folder. One Papyrus window at a time can write there."""

    def __init__(self, page_folder: str, storage: str, parent: Optional[QObject] = None) -> None:
        os.makedirs(storage, exist_ok=True)
        self._lock = QLockFile(os.path.join(storage, "in_use.lock"))
        self._lock.setStaleLockTime(0)
        self.is_kept = self._lock.tryLock(0)
        if self.is_kept:
            super().__init__("opendeck", parent)
            self.setPersistentStoragePath(os.path.join(storage, "storage"))
            self.setCachePath(os.path.join(storage, "cache"))
            self.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
        else:
            super().__init__(parent)            # nothing of this window is written to disk
        self.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        self.guard = RequestGuard(page_folder, self)
        self.setUrlRequestInterceptor(self.guard)
        self.downloadRequested.connect(save_download)


_profile: Optional[DeckProfile] = None


def shared_profile() -> DeckProfile:
    """One for the whole run: every page must be gone before its profile is."""
    global _profile
    if _profile is None:
        _profile = DeckProfile(app_paths.resource("assets", "opendeck"), os.path.join(app_paths.user_data_dir(), FOLDER),
                               QApplication.instance())
        if not _profile.is_kept:
            notify("Slides are already open in another Papyrus window. Changes made here are not kept: export the deck, "
                   "or use the other window.", "warning", title="Slides", key="slides.second_window")
    return _profile


def choose_target(name: str) -> str:
    start = os.path.join(os.path.expanduser("~"), "Documents")
    folder = start if os.path.isdir(start) else os.path.expanduser("~")
    kinds = {".html": "Web page (*.html)", ".odeck": "OpenDeck file (*.odeck)"}
    kind = kinds.get(os.path.splitext(name)[1].lower(), "All files (*)")
    path, _filter = QFileDialog.getSaveFileName(QApplication.activeWindow(), "Save", os.path.join(folder, name), kind)
    return path


def save_download(request: QWebEngineDownloadRequest) -> None:
    path = choose_target(request.downloadFileName())
    if not path:
        request.cancel()
        return
    request.setDownloadDirectory(os.path.dirname(path))
    request.setDownloadFileName(os.path.basename(path))

    def report(state: Any) -> None:
        if state == QWebEngineDownloadRequest.DownloadState.DownloadCompleted:
            notify(f"Saved as {os.path.basename(path)}.", "success", title="Slides", key="slides.saved")
        elif state == QWebEngineDownloadRequest.DownloadState.DownloadInterrupted:
            notify(f"The file was not saved: {request.interruptReasonString()}", "error", title="Slides", key="slides.saved")

    request.stateChanged.connect(report)
    request.accept()


def self_check(storage: str) -> str:
    """Load OpenDeck once, for ``Papyrus --self-check``."""
    from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop
    app = QApplication.instance()
    profile = DeckProfile(app_paths.resource("assets", "opendeck"), storage, app)
    view, loop, answer = QWebEngineView(), QEventLoop(), []
    view.setPage(QWebEnginePage(profile, view))
    view.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
    script = """(() => { localStorage.setItem('check', 'kept');
        return [localStorage.getItem('check'), offlineHead("'Inter', sans-serif", 'Papyrus').includes('data:font/woff2'),
                Array.from(document.styleSheets).length].join(' '); })()"""
    view.loadFinished.connect(lambda _ok: view.page().runJavaScript(script, lambda value: (answer.append(value), loop.quit())))
    QTimer.singleShot(30000, loop.quit)
    view.load(QUrl.fromLocalFile(app_paths.resource("assets", "opendeck", "index.html")))
    loop.exec()
    blocked = list(profile.guard.blocked)
    view.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    profile.deleteLater()
    if not answer or not str(answer[0]).startswith("kept true") or blocked:
        raise RuntimeError(f"OpenDeck did not work offline: {answer}, blocked {blocked}")
    return "loaded, saved and exported without a network"
