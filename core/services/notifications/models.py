"""What a notification carries, independent of how the GUI shows it."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

LEVELS = ("info", "success", "warning", "error")
# How long a toast stays when the caller does not say (ms). Problems stay longer
# than confirmations; a toast with a button stays long enough to reach it.
DEFAULT_DURATION = {"info": 5000, "success": 4000, "warning": 9000, "error": 12000}
ACTION_MIN_DURATION = 12000

# Action ids the GUI registers (core code may offer these buttons without importing gui/).
OPEN_AI_SETUP = "app.open_ai_setup"
OPEN_MEMORY_SETTINGS = "app.open_memory_settings"
OPEN_NOTIFICATION_SETTINGS = "app.open_notification_settings"


@dataclass(frozen=True)
class NotificationAction:
    """A button on the toast. ``action_id`` names a callback registered with the service."""
    label: str
    action_id: str
    payload: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Notification:
    message: str
    level: str = "info"
    title: str = ""
    key: str = ""                      # stable id used for de-duplication and "Don't show again"
    duration: int = 5000               # ms; 0 keeps it until closed
    action: Optional[NotificationAction] = None
    extra_actions: Tuple[NotificationAction, ...] = ()   # more buttons after ``action`` ("Show · Undo")
    can_silence: bool = False          # offer "Don't show again" (only with a key)
    source: str = "app"                # "app" or the plugin id that raised it
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


def normalized_level(level: str) -> str:
    level = str(level or "info").lower()
    return level if level in LEVELS else "info"
