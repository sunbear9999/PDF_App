"""Where Papyrus reads bundled files and writes user data, on every platform.

The program folder is read-only: an installed copy may live in a protected folder, and an
upgrade replaces it. Anything the user makes or downloads goes under ``user_data_dir()``.
"""
from __future__ import annotations

import os
import shutil
import sys

APP_FOLDER = "Papyrus Research"
LEGACY_FOLDER = ".papyrus_data"
DATA_DIR_ENV = "PAPYRUS_DATA_DIR"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def program_dir() -> str:
    """The folder holding bundled files (the repository root in development)."""
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        return bundled
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def resource(*parts: str) -> str:
    return os.path.join(program_dir(), *parts)


def core_resource(*parts: str) -> str:
    """A data file kept beside the core code (templates, bias datasets, help)."""
    return resource("core", *parts)


def shared_app_dir() -> str:
    """Per-user folder already used for blueprints, prompts and steps."""
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        base = os.getenv("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
    elif sys.platform == "darwin":
        base = os.path.join(home, "Library", "Application Support")
    else:
        base = os.getenv("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    return os.path.join(base, APP_FOLDER)


def user_data_dir() -> str:
    """Settings, models, plugins, logs. Windows uses one folder under LOCALAPPDATA; a
    ``.papyrus_data`` folder from an earlier build keeps being used, so nothing is lost."""
    override = os.environ.get(DATA_DIR_ENV, "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    legacy = os.path.join(os.path.expanduser("~"), LEGACY_FOLDER)
    if sys.platform == "win32" and not os.path.isdir(legacy):
        return shared_app_dir()
    return legacy


def _made(*parts: str, base: str = "") -> str:
    path = os.path.join(base or user_data_dir(), *parts)
    os.makedirs(path, exist_ok=True)
    return path


def logs_dir(base: str = "") -> str:
    return _made("logs", base=base)


def audio_dir(base: str = "") -> str:
    return _made("audio", base=base)


def bundled_plugins_dir() -> str:
    return resource("plugins")


def user_plugins_dir(base: str = "") -> str:
    """Plugins installed from packs; read after the bundled ones."""
    return _made("plugins", base=base)


def plugin_configs_dir(base: str = "") -> str:
    return os.path.join(base or user_data_dir(), "plugin_configs")


def plugin_data_dir(plugin_id: str, base: str = "") -> str:
    """Permanent data a plugin downloads or builds; kept across upgrades."""
    return _made("plugin_data", plugin_id, base=base)


def analysis_templates_path(base: str = "") -> str:
    """The user's editable analysis templates, started from the bundled ones."""
    path = os.path.join(base or user_data_dir(), "analysis_templates.json")
    copy_once(core_resource("analysis_templates.json"), path)
    return path


def copy_once(old: str, new: str) -> bool:
    """Copy data from an earlier location unless the new one exists. The original is kept.

    The copy is finished under a temporary name first, so an interrupted copy is retried
    instead of being mistaken for the user's data."""
    if not os.path.exists(old) or os.path.exists(new) or os.path.abspath(old) == os.path.abspath(new):
        return False
    staging = new + ".incoming"
    if os.path.isdir(staging):
        shutil.rmtree(staging)
    os.makedirs(os.path.dirname(new), exist_ok=True)
    if os.path.isdir(old):
        shutil.copytree(old, staging)
    else:
        shutil.copy2(old, staging)
    os.replace(staging, new)
    return True
