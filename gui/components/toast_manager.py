"""
gui/components/toast_manager.py

Slide-in toasts in the bottom-right corner of the main window: the only
presenter of ``EventBus.notification_requested(Notification)`` raised through
``core.services.notifications.NotificationService`` (``api.notify`` included).
Colours come from the active theme; a toast may carry one action button and a
"Don't show again" link for keyed notices.
"""
from __future__ import annotations

from typing import Dict, List, Optional, TYPE_CHECKING

from PySide6.QtCore import QEasingCurve, QObject, QPropertyAnimation, QRect, Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.services.notifications import Notification, NotificationAction
from gui.icons import with_icon

if TYPE_CHECKING:
    from gui.main_window import MainWindow

LEVEL_ICONS = {"info": "info", "success": "check", "warning": "warning", "error": "close"}
LEVEL_ROLES = {"info": "accent", "success": "success", "warning": "warning", "error": "error"}
FALLBACK_THEME = {"bg_panel": "#2b2b2b", "text_main": "#ffffff", "text_muted": "#aaaaaa",
                  "border": "#555555", "accent": "#0078D7", "success": "#00cc66",
                  "warning": "#ffaa00", "error": "#ff4444"}


def toast_style(theme: Dict[str, str], level: str) -> str:
    colors = {**FALLBACK_THEME, **{k: v for k, v in (theme or {}).items() if isinstance(v, str)}}
    role = colors[LEVEL_ROLES.get(level, "accent")]
    return (
        f"QFrame#ToastNotification {{ background-color: {colors['bg_panel']};"
        f" border: 1px solid {colors['border']}; border-left: 4px solid {role}; border-radius: 6px; }}"
        f"QLabel {{ color: {colors['text_main']}; background: transparent; border: none; }}"
        f"QLabel#ToastIcon, QLabel#ToastTitle {{ color: {role}; font-weight: bold; }}"
        f"QPushButton {{ color: {colors['text_muted']}; background: transparent; border: none; }}"
        f"QPushButton#ToastAction {{ color: {role}; border: 1px solid {role}; border-radius: 4px;"
        f" padding: 2px 10px; font-weight: bold; }}"
        f"QPushButton#ToastSilence {{ text-decoration: underline; }}"
    )


class ToastNotification(QFrame):
    WIDTH = 380
    MIN_HEIGHT = 48

    def __init__(self, notification: Notification, theme: Dict[str, str], parent: QWidget,
                 on_action=None, on_silence=None) -> None:
        super().__init__(parent)
        self.notification = notification
        self._on_action, self._on_silence = on_action, on_silence
        self.setObjectName("ToastNotification")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFixedWidth(self.WIDTH)
        self.setStyleSheet(toast_style(theme, notification.level))
        self.setAccessibleName(f"{notification.level} notification")
        self._build()
        self.setFixedHeight(max(self.MIN_HEIGHT, self.sizeHint().height()))
        self._anim: Optional[QPropertyAnimation] = None
        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self.dismiss)
        if notification.duration > 0:
            self._dismiss_timer.start(notification.duration)

    def _build(self) -> None:
        item = self.notification
        outer = QHBoxLayout(self)
        outer.setContentsMargins(10, 8, 6, 8)
        outer.setSpacing(8)
        icon = with_icon(QLabel(""), LEVEL_ICONS.get(item.level, "info"))
        icon.setObjectName("ToastIcon")
        icon.setAlignment(Qt.AlignmentFlag.AlignTop)
        outer.addWidget(icon)
        body = QVBoxLayout()
        body.setSpacing(4)
        if item.title:
            title = QLabel(item.title)
            title.setObjectName("ToastTitle")
            title.setWordWrap(True)
            body.addWidget(title)
        self.message_label = QLabel(item.message)
        self.message_label.setWordWrap(True)
        self.message_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.addWidget(self.message_label)
        buttons = self._buttons()
        if buttons is not None:
            body.addLayout(buttons)
        outer.addLayout(body, 1)
        close_btn = with_icon(QPushButton(""), "close")
        close_btn.setFixedSize(22, 22)
        close_btn.setToolTip("Close")
        close_btn.setAccessibleName("Close notification")
        close_btn.clicked.connect(self.dismiss)
        outer.addWidget(close_btn, 0, Qt.AlignmentFlag.AlignTop)

    def _buttons(self) -> Optional[QHBoxLayout]:
        item = self.notification
        self.action_button = self.silence_button = None
        if item.action is None and not item.extra_actions and not item.can_silence:
            return None
        row = QHBoxLayout()
        row.setSpacing(8)
        if item.action is not None:
            self.action_button = QPushButton(item.action.label)
            self.action_button.setObjectName("ToastAction")
            self.action_button.clicked.connect(self._act)
            row.addWidget(self.action_button)
        self.extra_buttons = []
        for extra in item.extra_actions:
            button = QPushButton(extra.label)
            button.setObjectName("ToastAction")
            button.clicked.connect(lambda _checked=False, a=extra: self._act(a))
            row.addWidget(button)
            self.extra_buttons.append(button)
        row.addStretch(1)
        if item.can_silence:
            self.silence_button = QPushButton("Don't show again")
            self.silence_button.setObjectName("ToastSilence")
            self.silence_button.setToolTip("Hide this kind of notice from now on (Settings → Notifications can bring it back)")
            self.silence_button.clicked.connect(self._silence)
            row.addWidget(self.silence_button)
        return row

    def _act(self, action=None) -> None:
        if self._on_action is not None:
            self._on_action(self.notification, action if isinstance(action, NotificationAction) else None)
        self.dismiss()

    def _silence(self) -> None:
        if self._on_silence is not None:
            self._on_silence(self.notification)
        self.dismiss()

    def show_at(self, y_pos: int) -> None:
        parent = self.parent()
        if not parent:
            return
        pw, h = parent.width(), self.height()
        end_rect = QRect(pw - self.WIDTH - 14, y_pos, self.WIDTH, h)
        start_rect = QRect(pw + 4, y_pos, self.WIDTH, h)
        self.setGeometry(start_rect)
        self.raise_()
        self.show()
        self._anim = QPropertyAnimation(self, b"geometry", self)
        self._anim.setDuration(240)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.setStartValue(start_rect)
        self._anim.setEndValue(end_rect)
        self._anim.start()

    def dismiss(self) -> None:
        self._dismiss_timer.stop()
        self.close()
        self.deleteLater()


class ToastManager(QObject):
    MAX_TOASTS = 4
    GAP = 8
    BOTTOM_MARGIN = 36  # clearance above status bar

    def __init__(self, main_window: "MainWindow", service=None) -> None:
        super().__init__(main_window)
        self._main_window = main_window
        self._service = service
        self._theme: Dict[str, str] = {}
        self._toasts: List[ToastNotification] = []

    def show_notification(self, notification: Notification) -> None:
        if not isinstance(notification, Notification):
            return
        for toast in list(self._toasts):            # a repeat replaces the visible copy
            if notification.key and toast.notification.key == notification.key:
                self._toasts.remove(toast)
                toast.dismiss()
        if len(self._toasts) >= self.MAX_TOASTS:
            self._toasts.pop(0).dismiss()
        toast = ToastNotification(notification, self._theme, self._main_window,
                                  on_action=self._run_action, on_silence=self._silence)
        toast.destroyed.connect(lambda _obj=None, t=toast: self._on_toast_destroyed(t))
        self._toasts.append(toast)
        self._reposition()

    def _on_notification(self, message: str, level: str, duration: int) -> None:
        """Compatibility shim for callers holding the old (message, level, duration) slot."""
        if self._service is not None:
            self._service.notify(message, level, duration=duration)
        else:
            self.show_notification(Notification(message=message, level=level, duration=duration))

    def _run_action(self, notification: Notification, action=None) -> None:
        action = action or notification.action
        if self._service is not None and action is not None:
            self._service.run_action(action)

    def _silence(self, notification: Notification) -> None:
        if self._service is not None:
            self._service.silence(notification.key)

    def _on_toast_destroyed(self, toast: ToastNotification) -> None:
        try:
            self._toasts.remove(toast)
        except ValueError:
            pass
        self._reposition()

    def visible_toasts(self) -> List[ToastNotification]:
        return list(self._toasts)

    def _reposition(self) -> None:
        mw = self._main_window
        try:
            bottom = mw.height() - self.BOTTOM_MARGIN
        except RuntimeError:              # the window is being destroyed with its toasts
            return
        for toast in reversed(self._toasts):
            try:
                top = bottom - toast.height()
                if not toast.isVisible():
                    toast.show_at(top)
                else:
                    toast.move(mw.width() - ToastNotification.WIDTH - 14, top)
                bottom = top - self.GAP
            except RuntimeError:
                pass

    def update_theme(self, theme: dict) -> None:
        self._theme = dict(theme or {})
        for toast in list(self._toasts):
            try:
                toast.setStyleSheet(toast_style(self._theme, toast.notification.level))
            except RuntimeError:
                pass
