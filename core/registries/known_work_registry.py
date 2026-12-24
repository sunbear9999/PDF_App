"""Answer "do I already have this work?" for Reading list recommendations.

A provider is ``fn(work) -> str``: given ``{"title", "authors", "year", "doi"}``
it returns a short badge ("In Zotero", "In my library") or "" when the work is
unknown to it. The core registers nothing here; plugins (a Zotero plugin, a
library manager) register through ``api.register_known_work_provider``. Works
already in the project are recognised by the core itself
(``reading_list/known_works.py``).

Providers run off the Qt thread and must be quick and local: no network call
per work.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

Provider = Callable[[Dict[str, Any]], str]


class KnownWorkRegistry:
    def __init__(self) -> None:
        self._providers: Dict[str, Tuple[Provider, Optional[str]]] = {}

    def register(self, provider_id: str, provider: Provider, plugin_id: Optional[str] = None) -> None:
        if not provider_id or not callable(provider):
            raise ValueError("A known-work provider needs an id and a callable.")
        self._providers[provider_id] = (provider, plugin_id)

    def unregister(self, provider_id: str) -> None:
        self._providers.pop(provider_id, None)

    def remove_by_plugin(self, plugin_id: str) -> None:
        self._providers = {k: v for k, v in self._providers.items() if v[1] != plugin_id}

    def ids(self) -> List[str]:
        return list(self._providers)

    def badge(self, work: Dict[str, Any]) -> str:
        """The first badge any provider gives the work ("" when none knows it)."""
        for provider_id, (provider, _plugin) in list(self._providers.items()):
            try:
                label = provider(work)
            except Exception:
                logging.getLogger(__name__).exception("Known-work provider %s failed", provider_id)
                continue
            if label:
                return str(label)[:40]
        return ""


_DEFAULT: Optional[KnownWorkRegistry] = None


def default_registry() -> KnownWorkRegistry:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = KnownWorkRegistry()
    return _DEFAULT
