from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional, List, Dict, Any
from .base import BasePayload

class EssayIntent(Enum):
    LIST = auto()
    LOAD = auto()
    SAVE = auto()

class EssayEvent(Enum):
    LIST_READY = auto()
    LOADED = auto()
    SAVED = auto()

@dataclass
class EssayPayload(BasePayload):
    essay_id: Optional[str] = None
    title: Optional[str] = None
    content: Optional[str] = None

@dataclass
class EssayEventPayload(BasePayload):
    essays: List[Dict[str, Any]] = field(default_factory=list)
    essay_id: Optional[str] = None
    title: Optional[str] = None
    content: Optional[str] = None
