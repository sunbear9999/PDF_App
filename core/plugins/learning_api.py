"""Help pages, guided walkthroughs and requirements that a plugin contributes.

    def on_load(self, api):
        api.register_help_topic({"id": "myplugin.overview", "title": ..., "summary": ..., "body": ..., "category": "Plugins"})
        api.register_walkthrough_condition("myplugin.has_items", lambda: bool(self.items))
        api.register_walkthrough({"id": "myplugin.first_steps", "title": ..., "steps": [...]})

Every id starts with the plugin's id. An id that is taken is refused, never replaced, and all of
it is removed when the plugin unloads. A walkthrough is data: it can point at controls and wait
for events and conditions, but it cannot run code or change research data.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Union


class LearningApiMixin:
    """Part of ``PapyrusAPI``."""

    def _own(self, item_id: str) -> str:
        item_id = str(item_id or "")
        if not self._plugin_id or not item_id.startswith(f"{self._plugin_id}."):
            raise ValueError(f"The id '{item_id}' must start with '{self._plugin_id}.'.")
        return item_id

    def register_walkthrough(self, definition: Union[dict, str]) -> bool:
        """Add a guided walkthrough: a mapping, or the path of a YAML file with the same fields.

        Returns False for a definition with mistakes. It is then left out, and the list of
        walkthroughs tells the user which one and why; the plugin itself keeps working.
        """
        registry = self._core.help_service.walkthroughs
        if isinstance(definition, dict):
            return registry.register_data(definition, self._plugin_id)
        return registry.register_file(str(definition), self._plugin_id)

    def register_help_topic(self, topic: Any) -> None:
        """Add a help page: a ``HelpTopic`` or a mapping with its fields."""
        from core.help.models import HelpTopic
        topic = HelpTopic(**topic) if isinstance(topic, dict) else topic
        registry = self._core.help_service.help_registry
        if registry.get(self._own(topic.id)) is not None:
            raise ValueError(f"The help topic '{topic.id}' already exists.")
        registry.register(replace(topic, plugin_id=self._plugin_id, namespace="plugin"))

    def register_capability(self, spec: Any, requirements=()) -> None:
        """Say what a feature needs (``CapabilitySpec``), with ``RequirementSpec`` for needs of your own.

        Give its id to ``DockActionSpec.capability``, a walkthrough's ``requires`` or
        ``CapabilityGate``: while something is missing, the control is greyed out and says what.
        """
        registry = self._core.capability_registry
        if registry.get(self._own(spec.id)) is not None:
            raise ValueError(f"The capability '{spec.id}' already exists.")
        for requirement in requirements:
            self._own(requirement.id)
            registry.register_requirement(replace(requirement, plugin_id=self._plugin_id))
        registry.register(replace(spec, plugin_id=self._plugin_id))
        self._core.capability_service.changed.emit()

    def register_walkthrough_condition(self, condition_id: str, check: Callable[[], bool]) -> None:
        """A fact a step may wait for. ``check()`` is asked once a second on the Qt thread while the
        step is on screen, so it must return at once: no files, no network, no long queries."""
        targets = self._core.help_service.ui_target_registry
        if targets.condition(self._own(condition_id)) is not None:
            raise ValueError(f"The condition '{condition_id}' already exists.")
        targets.register_condition(condition_id, lambda: self._checked(condition_id, check))

    def register_ui_target(self, target_id: str, widget_or_resolver: Any, topic_id: str = "") -> None:
        """Name a widget, or a function that returns it, so walkthroughs can highlight it and F1 finds its page."""
        targets = self._core.help_service.ui_target_registry
        if self._own(target_id) in targets.all_target_ids():
            raise ValueError(f"The target '{target_id}' already exists.")
        # Widgets are callable-free QObjects; anything callable is a resolver.
        register = targets.register_resolver if callable(widget_or_resolver) else targets.register_widget
        register(target_id, widget_or_resolver, topic_id=topic_id)

    def _checked(self, condition_id: str, check: Callable[[], bool]) -> bool:
        """A plugin's mistake must not reach the walkthrough: the step then simply waits."""
        try:
            return bool(check())
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Walkthrough condition %s failed and was removed", condition_id)
            self._core.help_service.ui_target_registry.register_condition(condition_id, lambda: False)
            return False

    def _cleanup_learning(self) -> None:
        help_service = getattr(self._core, "help_service", None)
        if help_service is not None:
            help_service.help_registry.remove_plugin_topics(self._plugin_id)
            help_service.tutorial_registry.remove_plugin_tutorials(self._plugin_id)
            help_service.walkthroughs.remove_by_plugin(self._plugin_id)
            if self._plugin_id:
                help_service.ui_target_registry.remove_prefix(f"{self._plugin_id}.")
        capabilities = getattr(self._core, "capability_registry", None)
        if capabilities is not None:
            capabilities.remove_by_plugin(self._plugin_id)


__all__ = ["LearningApiMixin"]
