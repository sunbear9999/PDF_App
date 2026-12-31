"""Undo for a highlight deleted in the small note box: the button on its notice."""
from core.services.notifications import current as current_notifications, notify

UNDO_ACTION = "notes.popover.undo_delete"
_UNDO_SERVICES = {}


def register_undo(service):
    notifications = current_notifications()
    if notifications is None:
        return False
    _UNDO_SERVICES["service"] = service

    def undo(payload):
        target = _UNDO_SERVICES.get("service")
        try:
            target.restore(payload["record"], expected_project=tuple(payload["project"]))
        except Exception as exc:  # restore runs off Qt; report through the one notice channel
            notify(f"Could not undo the delete: {exc}", "warning", key="note_undo_failed")
    notifications.register_action(UNDO_ACTION, undo, on_ui=False)
    return True
