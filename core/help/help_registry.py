"""
core/help/help_registry.py

Registry for HelpTopic objects. Provides registration, lookup, and full-text search.
IDs are namespaced ("core.X", "plugin.<id>.X", "pack.X") to avoid collisions.
"""
from __future__ import annotations

from typing import Optional

from core.help.categories import category_order, home_of
from core.help.models import HelpTopic
from core.help.search import SearchIndex
from core.registries import release_availability


class HelpRegistry:
    """
    Central store for all HelpTopic objects.

    Thread-safety: not required — all mutations happen at startup or in the GUI thread.
    Plugin content is tagged with plugin_id so it can be removed cleanly on unload.
    """

    def __init__(self) -> None:
        self._topics: dict[str, HelpTopic] = {}
        self._index = SearchIndex()

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register(self, topic: HelpTopic) -> None:
        """Register or overwrite a topic. Raises ValueError on ID conflict from a different owner."""
        existing = self._topics.get(topic.id)
        if existing and existing.plugin_id != topic.plugin_id:
            raise ValueError(
                f"HelpTopic '{topic.id}' is already owned by plugin '{existing.plugin_id}'; "
                f"cannot overwrite from '{topic.plugin_id}'"
            )
        topic.category, topic.subcategory = home_of(topic)
        self._topics[topic.id] = topic
        self._index.forget(topic.id)

    def register_many(self, topics: list[HelpTopic]) -> None:
        for t in topics:
            self.register(t)

    def unregister(self, topic_id: str) -> None:
        self._topics.pop(topic_id, None)

    def remove_plugin_topics(self, plugin_id: str) -> None:
        """Remove all topics owned by the given plugin. Called on plugin unload."""
        stale = [tid for tid, t in self._topics.items() if t.plugin_id == plugin_id]
        for tid in stale:
            del self._topics[tid]

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------

    def get(self, topic_id: str) -> Optional[HelpTopic]:
        """The topic with this id, or the one that replaced it."""
        found = self._topics.get(topic_id)
        return found or next((t for t in self._topics.values() if topic_id in t.replaces), None)

    @staticmethod
    def is_listed(topic: HelpTopic) -> bool:
        """In the contents and in search. Others open only by F1 or a link."""
        return topic.browsable and release_availability.is_available(topic.release)

    def listed(self) -> list[HelpTopic]:
        return [t for t in self._topics.values() if self.is_listed(t)]

    def contents(self) -> list[tuple[str, list[tuple[str, list[HelpTopic]]]]]:
        """[(category, [(subcategory, topics)])] in reading order, beginner pages first."""
        tree: dict[str, dict[str, list[HelpTopic]]] = {}
        for topic in self.listed():
            tree.setdefault(topic.category, {}).setdefault(topic.subcategory, []).append(topic)
        return [(category, [(sub, sorted(topics, key=lambda t: t.level != "beginner"))
                            for sub, topics in tree[category].items()])
                for category in sorted(tree, key=category_order)]

    def lookup_by_feature(self, feature_id: str) -> Optional[HelpTopic]:
        """Return the first topic whose feature_id matches (used by UITargetRegistry → F1)."""
        for t in self._topics.values():
            if t.feature_id == feature_id:
                return t
        return None

    def get_by_category(self, category: str) -> list[HelpTopic]:
        return [t for t in self._topics.values() if t.category == category]

    def get_categories(self) -> list[str]:
        seen: set[str] = set()
        cats: list[str] = []
        for t in self._topics.values():
            if t.category not in seen:
                seen.add(t.category)
                cats.append(t.category)
        return cats

    def all_topics(self) -> list[HelpTopic]:
        return list(self._topics.values())

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def search(self, query: str, max_results: int = 30) -> list[HelpTopic]:
        """Best match first. Every word counts; synonyms and small typing mistakes are understood."""
        return self._index.search(query, self.listed(), max_results)

    def __len__(self) -> int:
        return len(self._topics)
