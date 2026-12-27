"""Which folder each plugin is loaded from.

Plugins ship inside the program folder, which an upgrade replaces and which may be read-only.
Plugins the user installs (from a pack) live under the user data folder instead.
"""
from __future__ import annotations

import os
import re
from typing import Dict, Tuple

from core.utils import app_paths

# The plugins inside the installed program (main.spec). The others stay in the source code.
BUNDLED = ("zotero",)
_VERSION = re.compile(r"""^\s*version(?:\s*:\s*\w+)?\s*=\s*["']([^"']+)["']""", re.M)


def folders_in(root: str) -> Dict[str, str]:
    """{folder name: path} of every plugin directly under ``root``."""
    if not os.path.isdir(root):
        return {}
    return {entry: os.path.join(root, entry) for entry in os.listdir(root)
            if os.path.isfile(os.path.join(root, entry, "plugin.py"))}


def plugin_folders(user_root: str = "") -> Dict[str, str]:
    """Bundled plugins plus the user's. A user copy replaces a bundled plugin only when it is
    newer, so an old copy from a pack does not hide the version shipped with an upgrade."""
    found = folders_in(app_paths.bundled_plugins_dir())
    for entry, path in folders_in(user_root or app_paths.user_plugins_dir()).items():
        if entry not in found or _version(path) > _version(found[entry]):
            found[entry] = path
    return found


def _version(folder: str) -> Tuple[int, ...]:
    """Read without running the plugin's code."""
    try:
        with open(os.path.join(folder, "plugin.py"), encoding="utf-8", errors="replace") as stream:
            match = _VERSION.search(stream.read())
    except OSError:
        return ()
    return tuple(int(part) for part in re.findall(r"\d+", match.group(1))) if match else ()
