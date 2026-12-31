"""One help page: the short answer, more detail on request, what the feature needs, and links."""
from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import QTimer, QUrl, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QTextBrowser, QVBoxLayout, QWidget

from core.help import markup
from core.help.models import HelpTopic
from gui.help.help_images import add_images
from gui.help.help_links import ask_before_browser
from gui.icons import set_help_markdown, with_icon

MORE_LINK = "more"
HISTORY = 50


class HelpPage(QWidget):
    link_followed = Signal(str, str)            # kind, target; see core/help/markup.py

    def __init__(self, app_context, parent=None) -> None:
        super().__init__(parent)
        self._ctx = app_context
        self.topic: Optional[HelpTopic] = None
        self._open = False
        self._history: List[HelpTopic] = []
        self._drawn_width = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 0, 0, 0)
        layout.setSpacing(6)
        top = QHBoxLayout()
        self.back = with_icon(QPushButton("Back"), "previous")
        self.back.clicked.connect(self._go_back)
        self.title = QLabel()
        self.title.setObjectName("HelpTopicTitle")
        self.title.setWordWrap(True)
        top.addWidget(self.title, 1)
        top.addWidget(self.back)
        layout.addLayout(top)
        self.body = QTextBrowser()
        self.body.setObjectName("HelpTopicBody")
        self.body.setOpenLinks(False)
        self.body.anchorClicked.connect(self._clicked)
        layout.addWidget(self.body, 1)
        self._service = getattr(app_context, "capability_service", None)
        if hasattr(getattr(self._service, "changed", None), "connect"):
            self._service.changed.connect(self.refresh)
        self.back.hide()

    def show_topic(self, topic: HelpTopic) -> None:
        if topic is self.topic:
            return
        if self.topic is not None:
            self._history = [*self._history, self.topic][-HISTORY:]
        self._show(topic)

    def _show(self, topic: HelpTopic) -> None:
        self.topic, self._open = topic, False
        self.back.setVisible(bool(self._history))
        self.title.setText(topic.title)
        self.refresh()
        self.body.verticalScrollBar().setValue(0)

    def _go_back(self) -> None:
        if self._history:
            self._show(self._history.pop())

    def refresh(self) -> None:
        """Draw the page again, for example after an installation; the reading position stays."""
        if self.topic is None:
            return
        position = self.body.verticalScrollBar().value()
        text = self._text(self.topic)
        self._drawn_width = self.body.viewport().width()
        set_help_markdown(self.body, text)
        add_images(self.body, text)
        self.body.verticalScrollBar().setValue(position)

    def replace(self, topic: HelpTopic) -> None:
        """The same page with other words (the help editor's preview): place and folding stay."""
        self.topic = topic
        self.title.setText(topic.title)
        self.refresh()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(0, self, self._fit_images)

    def _fit_images(self) -> None:
        """Pictures are drawn for the width of the page."""
        if self.topic is not None and markup.IMAGE.search(self.topic.body) and self.body.viewport().width() != self._drawn_width:
            self.refresh()

    # ------------------------------------------------------------- text

    def _text(self, topic: HelpTopic) -> str:
        short, more = markup.split(topic.body)
        parts = [f"*{topic.summary}*", short]
        if more:
            parts.append(f"[{'Hide detail' if self._open else 'More detail'}]({MORE_LINK}:toggle)")
            if self._open:
                parts.append(more)
        if topic.plugin_id:
            parts.append(f"From the plugin “{topic.plugin_id}”.")
        parts += [self._needs(topic), self._links(topic)]
        return "\n\n".join(part for part in parts if part)

    def _needs(self, topic: HelpTopic) -> str:
        if self._service is None:
            return ""
        lines = []
        for capability in topic.capabilities:
            state = self._service.state(capability)
            if state is None or state.hidden:
                continue
            if not state.available:
                link = f" [Set up](settings:{state.target})" if state.target else ""
                lines.append(f"- {{icon:warning}} {state.message}{link}")
            elif state.improvements:
                lines.append(f"- {{icon:check}} {state.label}: {_lower_first(state.improvement_message)} "
                             f"[Options](settings:{state.improvement_target})")
            else:
                lines.append(f"- {{icon:check}} {state.label}: ready")
        return "### On this computer\n\n" + "\n".join(lines) if lines else ""

    def _links(self, topic: HelpTopic) -> str:
        registry = self._ctx.help_service.help_registry
        related = [registry.get(topic_id) for topic_id in topic.related_topics]
        lines = [f"- [{other.title}](topic:{other.id})" for other in related
                 if other is not None and other is not topic and registry.is_listed(other)]
        walkthroughs = getattr(self._ctx.help_service, "walkthroughs", None)
        for tutorial_id in topic.tutorial_ids:
            tutorial = walkthroughs.get(tutorial_id) if walkthroughs is not None else None
            if tutorial is not None:
                lines.append(f"- {{icon:play}} [Walkthrough: {tutorial.title}](tutorial:{tutorial.id})")
        return "### See also\n\n" + "\n".join(lines) if lines else ""

    # ------------------------------------------------------------- links

    def _clicked(self, url: QUrl) -> None:
        kind, target = url.scheme(), url.toString().partition(":")[2]
        if kind == MORE_LINK:
            self._open = not self._open
            self.refresh()
        elif kind in ("http", "https"):
            ask_before_browser(url, self)
        elif kind in markup.SCHEMES:
            self.link_followed.emit(kind, target)


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:]
