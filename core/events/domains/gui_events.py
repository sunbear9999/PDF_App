"""
GUI events — display settings changes, viewer state, theme updates.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import TYPE_CHECKING, Optional

from .base import BasePayload

if TYPE_CHECKING:
    from core.models.display_settings import SourceViewerDisplaySettings


class GuiEvent(Enum):
    """GUI-level events."""

    SOURCE_VIEWER_SETTINGS_CHANGED = auto()
    THEME_CHANGED = auto()
    DOCK_FOCUSED = auto()
    # A page viewer shows another page or source: ReadingPositionPayload (path, 0-based page).
    READING_POSITION_CHANGED = auto()
    # A saved scratchpad changed outside its editor (an app append): ScratchpadPayload.
    SCRATCHPAD_CHANGED = auto()


class GuiIntent(Enum):
    """User intents that trigger GUI changes."""

    UPDATE_DISPLAY_SETTINGS = auto()
    OPEN_SETTINGS_DIALOG = auto()
    # Point at a spot in an open page viewer: ReadingPositionPayload with rects (PDF points).
    SHOW_READING_SPOT = auto()


@dataclass
class GuiPayload(BasePayload):
    """GUI event payload."""

    settings: Optional[SourceViewerDisplaySettings] = None
    theme_name: Optional[str] = None
    dock_name: Optional[str] = None
    error: Optional[str] = None


MAX_SPOT_RECTS = 32     # a spot is a phrase or a note, never a page of geometry


@dataclass
class ReadingPositionPayload(BasePayload):
    """Where a page viewer is, or which spot to show in it. Small; treat as immutable (tuples only)."""

    source_path: str = ""
    page: int = 0
    page_count: int = 0
    rects: tuple = ()          # ((x0, y0, x1, y1), ...) in PDF points, at most MAX_SPOT_RECTS
    scroll: bool = False       # SHOW_READING_SPOT: also bring the spot into view

    @staticmethod
    def spot(source_path: str, page: int, rects, *, scroll: bool = False) -> "ReadingPositionPayload":
        boxes = tuple(tuple(float(v) for v in rect[:4]) for rect in list(rects or [])[:MAX_SPOT_RECTS]
                      if len(rect) >= 4)
        return ReadingPositionPayload(source_path=source_path or "", page=int(page or 0), rects=boxes, scroll=scroll)


@dataclass
class ScratchpadPayload(BasePayload):
    """Which saved scratchpad changed, its new revision, and the lines an app appended."""

    pad_id: str = ""
    revision: int = 0
    appended: tuple = ()
