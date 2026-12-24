"""The app's one notification channel (toasts).

Any code, core or plugin, on any thread, calls :meth:`NotificationService.notify`.
The service de-duplicates by key, honours "Don't show again", holds what arrives
before the window exists, and emits ``bus.notification_requested(Notification)``;
the GUI's ToastManager is the only presenter. Buttons on a toast name an action
registered here, so core code can offer "Re-embed" or "Open AI Setup" without
importing the GUI. ``api.notify`` and the legacy ``plugin_notification_requested``
signal are routed through this service.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from core.services.notifications.models import (
    ACTION_MIN_DURATION, DEFAULT_DURATION, Notification, NotificationAction, normalized_level,
)

DEFAULT_COOLDOWN_S = 30.0          # the same key is not repeated within this window
HISTORY = 50
MAX_PENDING = 20
SETTINGS_SCOPE = ("PDFMultitool", "Notifications")
SILENCED_KEY = "silenced_keys"


class _Action:
    __slots__ = ("callback", "on_ui", "plugin_id")

    def __init__(self, callback, on_ui, plugin_id):
        self.callback, self.on_ui, self.plugin_id = callback, on_ui, plugin_id


class NotificationService:
    def __init__(self, bus=None, *, persist: bool = True):
        self._bus = bus
        self._persist = persist
        self._lock = threading.RLock()
        self._last_shown: Dict[str, float] = {}
        self._actions: Dict[str, _Action] = {}
        self._history: Deque[Notification] = deque(maxlen=HISTORY)
        self._pending: List[Notification] = []
        self._presenter_ready = False
        self._silenced = set(self._load_silenced())
        self._legacy = getattr(bus, "plugin_notification_requested", None)
        if self._legacy is not None:
            self._legacy.connect(self._on_legacy_signal)

    def detach(self) -> None:
        """Stop listening to the shared bus (the EventBus is a process singleton)."""
        legacy, self._legacy = self._legacy, None
        if legacy is not None:
            try:
                legacy.disconnect(self._on_legacy_signal)
            except (RuntimeError, TypeError):
                pass

    # ------------------------------------------------------------ raising

    def notify(self, message: str, level: str = "info", *, title: str = "", key: str = "",
               duration: Optional[int] = None, action: Optional[NotificationAction] = None,
               once: bool = False, cooldown: Optional[float] = None, can_silence: bool = False,
               source: str = "app", extra_actions: tuple = ()) -> bool:
        """Show a toast. Returns False when it was suppressed (duplicate, silenced or empty).

        ``once`` shows a keyed notification at most once per session; otherwise the
        same key is not repeated within ``cooldown`` seconds (default 30)."""
        text = str(message or "").strip()
        if not text:
            return False
        level = normalized_level(level)
        if not self._admit(key, once, DEFAULT_COOLDOWN_S if cooldown is None else float(cooldown)):
            return False
        item = Notification(
            message=text, level=level, title=str(title or ""), key=str(key or ""),
            duration=self._duration(level, duration, action or (extra_actions[0] if extra_actions else None)),
            action=action, extra_actions=tuple(extra_actions or ()),
            can_silence=bool(can_silence and key), source=str(source or "app"))
        self._deliver(item)
        return True

    def _admit(self, key: str, once: bool, cooldown: float) -> bool:
        if not key:
            return True
        now = time.monotonic()
        with self._lock:
            if key in self._silenced:
                return False
            last = self._last_shown.get(key)
            if last is not None and (once or now - last < cooldown):
                return False
            self._last_shown[key] = now
        return True

    @staticmethod
    def _duration(level: str, duration: Optional[int], action) -> int:
        value = DEFAULT_DURATION[level] if duration is None else max(0, int(duration))
        if action is not None and value:
            value = max(value, ACTION_MIN_DURATION)
        return value

    def _deliver(self, item: Notification) -> None:
        with self._lock:
            self._history.append(item)
            if not self._presenter_ready:
                self._pending = (self._pending + [item])[-MAX_PENDING:]
                return
        self._emit(item)

    def _emit(self, item: Notification) -> None:
        signal = getattr(self._bus, "notification_requested", None)
        if signal is None:
            print(f"[Notification] {item.level}: {item.message}")
            return
        try:
            signal.emit(item)
        except RuntimeError:            # bus torn down at exit
            pass

    def _on_legacy_signal(self, message: str, level: str, duration: int) -> None:
        self.notify(message, level, duration=duration, source="legacy")

    def presenter_ready(self) -> None:
        """The GUI presenter is connected: show what arrived during start-up."""
        with self._lock:
            self._presenter_ready = True
            pending, self._pending = self._pending, []
        for item in pending:
            self._emit(item)

    def history(self) -> List[Notification]:
        with self._lock:
            return list(self._history)

    def forget_key(self, key: str) -> None:
        """Allow ``key`` to show again now (e.g. after the condition was fixed)."""
        with self._lock:
            self._last_shown.pop(key, None)

    # ------------------------------------------------------------ actions

    def register_action(self, action_id: str, callback: Callable[[Dict[str, Any]], Any], *,
                        on_ui: bool = False, plugin_id: Optional[str] = None) -> None:
        """``callback(payload)`` runs when a toast button with this id is clicked.

        Callbacks run on a background thread unless ``on_ui`` (dialogs, docks)."""
        if not action_id or not callable(callback):
            raise ValueError("A notification action needs an id and a callable.")
        with self._lock:
            self._actions[action_id] = _Action(callback, bool(on_ui), plugin_id)

    def unregister_action(self, action_id: str) -> None:
        with self._lock:
            self._actions.pop(action_id, None)

    def remove_by_plugin(self, plugin_id: str) -> None:
        with self._lock:
            for action_id in [a for a, spec in self._actions.items() if spec.plugin_id == plugin_id]:
                del self._actions[action_id]

    def has_action(self, action_id: str) -> bool:
        with self._lock:
            return action_id in self._actions

    def run_action(self, action: NotificationAction) -> bool:
        """Called by the presenter (Qt thread) when the button is clicked."""
        with self._lock:
            spec = self._actions.get(action.action_id)
        if spec is None:
            return False
        payload = dict(action.payload or {})
        if spec.on_ui:
            self._call(action.action_id, spec.callback, payload)
        else:
            threading.Thread(target=self._call, args=(action.action_id, spec.callback, payload),
                             name=f"notification-action-{action.action_id}", daemon=True).start()
        return True

    def _call(self, action_id: str, callback, payload) -> None:
        try:
            callback(payload)
        except Exception as exc:
            self.notify(f"That action failed: {exc}", "error", key=f"action_failed.{action_id}")

    # ------------------------------------------------------------ silencing

    def silence(self, key: str) -> None:
        if not key:
            return
        with self._lock:
            self._silenced.add(key)
            keys = sorted(self._silenced)
        self._save_silenced(keys)

    def silenced_keys(self) -> List[str]:
        with self._lock:
            return sorted(self._silenced)

    def reset_silenced(self) -> None:
        with self._lock:
            self._silenced.clear()
        self._save_silenced([])

    def _settings(self):
        if not self._persist:
            return None
        try:
            from PySide6.QtCore import QSettings
            return QSettings(*SETTINGS_SCOPE)
        except Exception:
            return None

    def _load_silenced(self) -> Tuple[str, ...]:
        settings = self._settings()
        if settings is None:
            return ()
        value = settings.value(SILENCED_KEY, [])
        if isinstance(value, str):
            value = [value] if value else []
        return tuple(str(v) for v in (value or ()) if v)

    def _save_silenced(self, keys: List[str]) -> None:
        settings = self._settings()
        if settings is not None:
            settings.setValue(SILENCED_KEY, keys)


# --------------------------------------------------------------- module access
# Deep code (retrieval, schedulers) reaches the running app's service without
# threading it through every constructor. Nothing is shown when none is installed.

_installed: Optional[NotificationService] = None


def install(service: Optional[NotificationService]) -> None:
    """Make ``service`` the app's channel; a previous one stops listening to the bus."""
    global _installed
    previous, _installed = _installed, service
    if previous is not None and previous is not service:
        previous.detach()


def current() -> Optional[NotificationService]:
    return _installed


def notify(message: str, level: str = "info", **options) -> bool:
    service = _installed
    return service.notify(message, level, **options) if service is not None else False
