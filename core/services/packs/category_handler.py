"""Category extension contract for pack serialization."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional


@dataclass(frozen=True)
class PackCategoryHandler:
    """All operations required for one independently packaged category."""

    collect: Callable
    write: Callable
    preview: Callable
    apply: Callable
    # items -> ids of those that would overwrite something different; None when nothing can clash
    conflicts: Optional[Callable] = None
