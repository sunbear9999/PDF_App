"""The library's own copies of documents. Names stored in the database are relative, never absolute."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import uuid
from typing import Callable, List

COPY_BYTES = 1024 * 1024


class Cancelled(Exception):
    """The user stopped the operation; whatever it had started is undone."""


def slug(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", os.path.splitext(os.path.basename(name))[0].lower()).strip("-")
    return cleaned[:60].strip("-") or "document"


class LibraryFiles:
    def __init__(self, folder: str) -> None:
        self.folder = folder
        os.makedirs(folder, exist_ok=True)

    def path(self, file_name: str) -> str:
        """Absolute path of a stored file; "" for a name that would leave the folder."""
        if not file_name or os.path.basename(file_name) != file_name or file_name in {".", ".."}:
            return ""
        return os.path.join(self.folder, file_name)

    def contains(self, path: str) -> bool:
        folder = os.path.normcase(os.path.abspath(self.folder))
        return os.path.normcase(os.path.dirname(os.path.abspath(path or ""))) == folder

    def checksum(self, path: str, cancelled: Callable[[], bool] = lambda: False) -> str:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            while chunk := handle.read(COPY_BYTES):
                if cancelled():
                    raise Cancelled()
                digest.update(chunk)
        return digest.hexdigest()

    def adopt(self, path: str, checksum: str, original_name: str = "") -> str:
        """Copy a file in under a name derived from its content; an identical copy is reused."""
        extension = os.path.splitext(original_name or path)[1].lower()
        name = f"{slug(original_name or path)}-{checksum[:12]}{extension}"
        target = os.path.join(self.folder, name)
        if os.path.isfile(target) and self.checksum(target) == checksum:
            return name
        temporary = os.path.join(self.folder, f".incoming-{uuid.uuid4().hex}")
        try:
            shutil.copyfile(path, temporary)
            if self.checksum(temporary) != checksum:
                raise OSError("The file changed while it was being copied. Try again.")
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)
        return name

    def remove(self, file_name: str) -> None:
        path = self.path(file_name)
        if path and os.path.isfile(path):
            try:
                os.remove(path)
            except OSError as exc:          # Windows: still open in a viewer. Swept at the next start.
                print(f"[MethodologyLibrary] Could not delete {file_name} yet: {exc}")

    def leftovers(self, known: set) -> List[str]:
        return [name for name in os.listdir(self.folder)
                if name not in known and os.path.isfile(os.path.join(self.folder, name))]
