"""Open a vector index; when its files cannot be read, set them aside and start an empty one."""
from __future__ import annotations

import gc
import os
import time
from typing import Callable

KEPT_SUFFIX = "_unreadable_"
NOT_DAMAGE = ("locked", "permission", "readonly", "read-only", "disk is full", "no space", "in use")   # passes by itself


def open_or_replace(folder: str, open_folder: Callable[[str], None]) -> bool:
    """True when the old index had to be set aside. It is renamed, never deleted."""
    existed = os.path.isdir(folder) and bool(os.listdir(folder))
    try:
        open_folder(folder)
        return False
    except BaseException as exc:                # Chroma's Rust core raises panics outside Exception
        if isinstance(exc, (KeyboardInterrupt, SystemExit, OSError, MemoryError)) or not existed \
                or any(word in str(exc).lower() for word in NOT_DAMAGE):
            raise
        reason = type(exc).__name__
    gc.collect()                                # Windows cannot rename files that are still open
    kept = folder + KEPT_SUFFIX + time.strftime("%Y%m%d%H%M%S")
    os.rename(folder, kept)
    print(f"[VectorStore] The index could not be read ({reason}); it was set aside.")
    _forget_open_clients()
    open_folder(folder)
    return True


def _forget_open_clients() -> None:
    """Chroma keeps one system per path; without this the new folder reuses the failed one."""
    try:
        from chromadb.api.shared_system_client import SharedSystemClient
        SharedSystemClient.clear_system_cache()
    except (ImportError, AttributeError):
        pass
