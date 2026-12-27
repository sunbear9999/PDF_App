"""Keeps built-in web pages off the internet, for example when pasted text contains a web image."""
from __future__ import annotations

from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor

LOCAL_SCHEMES = {"file", "data", "blob", "qrc", "about", "devtools", "chrome-extension"}


class OfflineGuard(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info) -> None:
        if info.requestUrl().scheme() not in LOCAL_SCHEMES:
            info.block(True)
