from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, List, Optional
from .base import BasePayload
from core.models.extraction_models import SourceLocation
class DocumentIntent(Enum):
    OPEN = auto()
    ADD_FILES = auto()
    TRANSCRIBE = auto()
    SHOW_OCR_BANNER = auto()
    RELOAD_PAGE = auto()
    EXTRACT_PAGES = auto()
    CREATE_HIGHLIGHT = auto()
    CREATE_HIGHLIGHT_FROM_TEXT = auto()
    UPDATE_HIGHLIGHT_NOTE = auto()
    UPDATE_HIGHLIGHT_COLOR = auto()
    DELETE_HIGHLIGHT = auto()
    FIND_TEXT = auto()      # Open the viewer search bar and search for text
    JUMP_TO_LOCATION = auto()  # Open path/source_id if needed and go to page_num (+ rects or annot_id): one request, no delay

@dataclass
class DocumentPayload(BasePayload):
    path: Optional[str] = None
    source_id: Optional[str] = None
    source_type: Optional[str] = None
    paths: Optional[List[str]] = None
    page_num: Optional[int] = None
    timestamp: Optional[float] = None
    save_path: Optional[str] = None
    page_range: Optional[str] = None
    annot_id: Optional[str] = None
    text: Optional[str] = None
    note: Optional[str] = None
    color: Any = None
    rects: Optional[List[Any]] = None
    doc_name: Optional[str] = None
    # Format-neutral location (char_start/char_end for reflowable formats,
    # page_num/bbox for paginated ones) — additive; existing page_num/rects
    # consumers are untouched. See core.models.extraction_models.SourceLocation.
    locator: Optional[SourceLocation] = None
    context: Dict[str, Any] = field(default_factory=dict)


def opens_at_place(payload: Any) -> bool:
    """True when a source is opened to show one place in it: "Book" reading, which has no such places, stays out."""
    context = getattr(payload, "context", None) or {}
    return bool(context.get("source_anchor") or context.get("at_page"))


class AnnotationIntent(Enum):
    EDIT_POPUP = auto()
    FORCE_REDRAW = auto()
    JUMP_TO_PAGE = auto()


@dataclass
class AnnotationPayload(BasePayload):
    target_annot: object = None
    annot_id: Optional[str] = None
    page_num: Optional[int] = None
    pdf_path: Optional[str] = None    # legacy PDF-only name; kept for existing readers
    source_path: Optional[str] = None  # format-neutral successor to pdf_path
    locator: Optional[SourceLocation] = None


class DocumentEvent(Enum):
    HIGHLIGHT_CREATED = auto()
    HIGHLIGHT_UPDATED = auto()
    HIGHLIGHT_DELETED = auto()
    PDF_SWITCHED = auto()
    PDF_RENAMED = auto()
    PDF_REMOVED = auto()
    DOCUMENT_OPENED = auto()
    DOCUMENT_ADDED = auto()


class SourceIntent(Enum):
    ADD_FILES = auto()
    OPEN = auto()
    RENAME = auto()
    REMOVE = auto()
    JUMP_TO_LOCATION = auto()
    TRANSCRIBE = auto()


@dataclass
class SourcePayload(BasePayload):
    path: Optional[str] = None
    source_id: Optional[str] = None
    source_type: Optional[str] = None
    paths: Optional[List[str]] = None
    old_path: Optional[str] = None
    new_path: Optional[str] = None
    page_num: Optional[int] = None
    timestamp: Optional[float] = None
    rects: Optional[List[Any]] = None
    locator: Optional[SourceLocation] = None
    context: Dict[str, Any] = field(default_factory=dict)


class SourceEvent(Enum):
    ADDED = auto()
    OPENED = auto()
    SWITCHED = auto()
    RENAMED = auto()
    REMOVED = auto()


class VideoEvent(Enum):
    TRANSCRIPTION_STARTED = auto()
    TRANSCRIPTION_PROGRESS = auto()
    TRANSCRIPTION_COMPLETED = auto()
    TRANSCRIPTION_FAILED = auto()


@dataclass
class VideoEventPayload(BasePayload):
    path: Optional[str] = None
    source_id: Optional[str] = None
    source_type: Optional[str] = "video"
    status: Optional[str] = None
    progress: Optional[float] = None
    language: Optional[str] = None
    model: Optional[str] = None
    segments: Optional[List[Dict[str, Any]]] = None
    text: Optional[str] = None
    error: Optional[str] = None
    context: Dict[str, Any] = field(default_factory=dict)


@dataclass
class DocumentEventPayload(BasePayload):
    path: Optional[str] = None
    source_id: Optional[str] = None
    source_type: Optional[str] = None
    old_path: Optional[str] = None
    old_source_id: Optional[str] = None
    new_path: Optional[str] = None
    new_source_id: Optional[str] = None
    annot_id: Optional[str] = None
    changes: Dict[str, Any] = field(default_factory=dict)
    highlight_data: Dict[str, Any] = field(default_factory=dict)
    doc: Any = None
    needs_ocr: bool = False
    timestamp: Optional[float] = None
    context: Dict[str, Any] = field(default_factory=dict)
