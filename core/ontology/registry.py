# core/ontology/registry.py
"""The OntologyRegistry singleton. Definitions live in sibling modules and are re-exported here."""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, Optional, Type

from core.models.ontology_model import EntityType, RelationType, ViewType
from core.ontology.blueprints import (  # noqa: F401  (re-exported for plugins)
    ActionDefinition, ComputedMetricDefinition, EntityBlueprint, FieldDefinition, NodePreset, RelationBlueprint,
    RelationTrait, RenderBlockDefinition, ViewBlueprint, VisualStyleDefinition, _matches_type,
)
from core.ontology.plugins import (  # noqa: F401
    BaseOntologyEdgePlugin, BaseOntologyNodePlugin, ClaimNodePlugin, ContradictsEdgePlugin,
    EvidenceNodePlugin, ImpliesEdgePlugin, RefutesEdgePlugin, SupportsEdgePlugin,
)
from core.ontology.metrics import *  # noqa: F401,F403
from core.ontology.metrics import (  # noqa: F401
    _claim_confidence, _claim_evidence_relations, _claim_unique_source_count, _inherited_evidence_relations,
    _relation_strength,
)


class OntologyRegistry:
    _instance = None
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance.entities, cls._instance.relations, cls._instance.views, cls._instance.actions = {}, {}, {}, {}
            cls._instance.node_plugins, cls._instance.edge_plugins = {}, {}
            cls._instance.presets = {}
            cls._instance._active_controllers: Dict[str, dict] = {}
            cls._instance._register_core_ontology()
        return cls._instance

    def register_entity(self, blueprint: EntityBlueprint): self.entities[blueprint.type_key] = blueprint
    def register_relation(self, blueprint: RelationBlueprint): self.relations[blueprint.type_key] = blueprint
    def register_node_plugin(self, plugin_cls: Type[BaseOntologyNodePlugin]):
        self.node_plugins[plugin_cls.type_key] = plugin_cls
        self.register_entity(plugin_cls.to_blueprint())

    def register_edge_plugin(self, plugin_cls: Type[BaseOntologyEdgePlugin]):
        self.edge_plugins[plugin_cls.type_key] = plugin_cls
        self.register_relation(plugin_cls.to_blueprint())

    def get_node_plugin(self, type_key: str) -> Type[BaseOntologyNodePlugin]:
        return self.node_plugins.get(type_key) or self.node_plugins.get(EntityType.TEXT.value) or BaseOntologyNodePlugin

    def get_edge_plugin(self, type_key: str) -> Type[BaseOntologyEdgePlugin]:
        return self.edge_plugins.get(type_key) or self.edge_plugins.get(RelationType.BASIC.value) or BaseOntologyEdgePlugin

    def register_view(self, blueprint: ViewBlueprint): self.views[blueprint.type_key] = blueprint
    def register_preset(self, preset: NodePreset): self.presets[preset.key] = preset
    def all_presets(self) -> Iterable[NodePreset]: return self.presets.values()

    def pickable_entities(self) -> Iterable[EntityBlueprint]:
        """Types offered in "Add node" / "Change type": deprecated v1 types are hidden."""
        return [bp for bp in self.entities.values() if not getattr(bp, "deprecated", False)]

    def pickable_relations(self) -> Iterable[RelationBlueprint]:
        return [bp for bp in self.relations.values() if not getattr(bp, "deprecated", False)]
    def register_action(self, action: ActionDefinition): self.actions[action.id] = action

    def get_entity_blueprint(self, type_key: str) -> EntityBlueprint: return self.entities.get(type_key) or self.entities[EntityType.TEXT.value]
    def get_relation_blueprint(self, type_key: str) -> RelationBlueprint: return self.relations.get(type_key) or self.relations[RelationType.BASIC.value]
    def get_view_blueprint(self, type_key: str) -> ViewBlueprint: return self.views.get(type_key) or self.views[ViewType.GRAPH.value]
    def get_action_definition(self, action_id: str) -> Optional[ActionDefinition]: return self.actions.get(action_id)

    def all_entities(self) -> Iterable[EntityBlueprint]: return self.entities.values()
    def all_relations(self) -> Iterable[RelationBlueprint]: return self.relations.values()
    def all_views(self) -> Iterable[ViewBlueprint]: return self.views.values()
    def all_actions(self) -> Iterable[ActionDefinition]: return self.actions.values()

    def remove_by_plugin(self, plugin_id: str) -> None:
        for attr in ("entities", "relations", "views", "actions", "node_plugins", "edge_plugins", "presets"):
            setattr(self, attr, {k: v for k, v in getattr(self, attr).items()
                                 if getattr(v, "plugin_id", None) != plugin_id})
        self.remove_active_controllers_by_plugin(plugin_id)

    # ----------------------------------------------------------------
    # Active controller registry
    # ----------------------------------------------------------------

    def register_active_node(
        self,
        type_key: str,
        controller_cls: type,
        requires_internet: bool = False,
        plugin_id: str = "",
    ) -> None:
        """Register an ActiveController for *type_key*.

        :param type_key: Entity type key the controller manages.
        :param controller_cls: A subclass of ``ActiveController``.
        :param requires_internet: True if the controller makes network calls.
        :param plugin_id: Owner plugin (for cleanup on hot-reload).
        """
        self._active_controllers[type_key] = {
            "controller": controller_cls(),
            "requires_internet": requires_internet,
            "plugin_id": plugin_id,
            "timer": None,  # QTimer injected by PluginControllerManager
        }

    def get_active_controller(self, type_key: str) -> Optional[dict]:
        """Return the controller meta-dict for *type_key*, or None."""
        return self._active_controllers.get(type_key)

    def remove_active_controllers_by_plugin(self, plugin_id: str) -> None:
        """Stop timers and remove all controllers belonging to *plugin_id*."""
        for key, meta in list(self._active_controllers.items()):
            if meta.get("plugin_id") == plugin_id:
                timer = meta.get("timer")
                if timer is not None:
                    try:
                        timer.stop()
                    except Exception:
                        pass
                self._active_controllers.pop(key, None)

    def validate_relation(self, relation_type: str, source_type: str, target_type: str) -> bool:
        return self.get_relation_blueprint(relation_type).allows(source_type, target_type)

    def compute_metrics(self, entity, relations, get_entity: Callable[[str], Optional[Any]]) -> Dict[str, Any]:
        plugin_cls = self.node_plugins.get(entity.entity_type)
        if plugin_cls:
            return plugin_cls.calculate_metrics(entity, relations, get_entity)
        blueprint = self.get_entity_blueprint(entity.entity_type)
        if getattr(blueprint, "metric_profile", None):
            from core.ontology.rollups import rollup_metrics
            return rollup_metrics(entity, relations, get_entity, self)
        return {metric.key: metric.compute(entity, relations, get_entity) for metric in blueprint.computed_metrics}
    
    def _register_core_ontology(self):
        from core.ontology.core_entities import register_core_entities
        from core.ontology.core_relations import register_core_relations
        from core.ontology.core_entities_v2 import PRESETS
        register_core_entities(self)
        register_core_relations(self)
        for preset in PRESETS:
            self.register_preset(preset)
