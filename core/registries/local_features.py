"""The one door to features that are still being built and are not part of this version.

Their code stays on the developer's computer, in packages that git ignores (``core/unfinished``,
``gui/unfinished``). When a package is there, it adds its own steps, blueprints, services, prompts
and tabs through the functions below; when it is not, every call returns its default. Released code
never imports an unfinished module by name, so the app is the same with or without them.
"""
from __future__ import annotations

import importlib
from importlib.util import find_spec
from typing import Any

CORE, GUI = "core.unfinished", "gui.unfinished"


def hook(name: str, *, package: str = CORE):
    """The function ``name`` in the ``hooks`` module of the local package, or None.

    Not in the package itself: loading ``unfinished/features.py`` would replace a function ``features`` there.
    """
    if find_spec(package) is None:
        return None
    return getattr(importlib.import_module(f"{package}.hooks"), name, None)


def call(name: str, *args: Any, default: Any = None, package: str = CORE, **kwargs: Any) -> Any:
    found = hook(name, package=package)
    return default if found is None else found(*args, **kwargs)
