"""
core/services/packs/dependency_analysis.py

Dependency analysis for the .ppack import/export system.

Holds the results an item kind reports when it needs other items (the user is warned when
exporting or importing without them), and finds items that would overwrite local ones.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Set


# Categories that require a security warning before import
UNSAFE_CATEGORIES: Set[str] = {"plugins"}

# Categories that are always safe
SAFE_CATEGORIES: frozenset = frozenset({"themes", "layouts", "shortcuts", "plugin_configs"})


# ─────────────────────────────────────────────────────────────────────────────
# Dependency result models
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class ItemDeps:
    """Dependencies for a single exportable/importable item."""
    item_id: str
    category: str
    prompt_deps: List[str] = field(default_factory=list)
    step_deps: List[str] = field(default_factory=list)

    @property
    def has_deps(self) -> bool:
        return bool(self.prompt_deps or self.step_deps)


@dataclass
class ExportDepWarning:
    """A dependency that is missing from the user's export selection."""
    item_id: str          # the item being exported
    category: str         # its category
    missing_dep_id: str   # the dependency not included in selection
    dep_category: str     # category of the missing dependency
    dep_exists_locally: bool = True  # False if it's not a user-custom item


@dataclass
class ImportDepWarning:
    """A dependency that is required by an imported item but absent locally."""
    item_id: str          # the item being imported
    category: str         # its category
    missing_dep_id: str   # the required dep not present in user's app
    dep_category: str     # category of the missing dep
    dep_in_pack: bool = False  # True if the dep is also in the .ppack


@dataclass
class ConflictItem:
    """An item in the import pack that collides with an existing local item."""
    item_id: str
    category: str
    display_name: str


def get_export_warnings(
    selection: Dict[str, List[str]],
    dep_map: Dict[str, ItemDeps],
) -> List[ExportDepWarning]:
    """
    Check which dependencies of selected items are NOT included in the selection.
    Returns a list of warnings for deps that should be added.
    """
    selected_prompts = set(selection.get("prompts", []))
    selected_steps = set(selection.get("steps", []))

    warnings: List[ExportDepWarning] = []
    for item_id, deps in dep_map.items():
        for p in deps.prompt_deps:
            if p not in selected_prompts:
                warnings.append(ExportDepWarning(
                    item_id=item_id,
                    category=deps.category,
                    missing_dep_id=p,
                    dep_category="prompts",
                    dep_exists_locally=True,
                ))
        for s in deps.step_deps:
            if s not in selected_steps:
                warnings.append(ExportDepWarning(
                    item_id=item_id,
                    category=deps.category,
                    missing_dep_id=s,
                    dep_category="steps",
                    dep_exists_locally=True,
                ))
    return warnings


def find_import_conflicts(
    pack_categories: Dict[str, List],
    selection: Dict[str, List[str]],
    prompt_manager,
    theme_manager,
    layout_manager,
) -> List[ConflictItem]:
    """
    Return all items in the import selection that already exist locally.
    """
    conflicts: List[ConflictItem] = []

    local_prompts = set(getattr(prompt_manager, "custom_prompts", {}).keys())
    local_themes = set(getattr(theme_manager, "_user_themes", {}).keys()) if theme_manager else set()

    layout_names = set()
    if layout_manager:
        try:
            layout_names = set(layout_manager.get_template_names())
        except Exception:
            pass

    def _check(cat, items, local_set):
        sel = selection.get(cat, [])
        for item in items:
            if sel and item.item_id not in sel:
                continue
            if item.item_id in local_set:
                conflicts.append(ConflictItem(item.item_id, cat, item.display_name))

    _check("prompts", pack_categories.get("prompts", []), local_prompts)
    _check("themes", pack_categories.get("themes", []), local_themes)
    _check("layouts", pack_categories.get("layouts", []), layout_names)

    return conflicts
