"""Built-in To-do groups and kinds. Plugins register theirs the same way through ``api.todo``.

Each add point builds its link with a stable ``ref`` (a DOI or normalised title, a
canonical entity key, a sorted merge pair…), which is the duplicate key, and puts the
linked ``source_id`` in the link when there is one.
"""
from __future__ import annotations

from core.registries.todo_registry import (
    COMPLETION_AUTO, COMPLETION_SUGGEST, TodoGroupSpec, TodoKindSpec, TodoRegistry,
)

GROUP_TASKS = ""  # manual items with no group show at the top of a list

BUILTIN_GROUPS = (
    TodoGroupSpec("sources_to_find", "Sources to find", "books", 100,
                  description="Works cited in your sources that are not in the project yet."),
    TodoGroupSpec("passages_to_read", "Passages to read", "book", 110,
                  description="Page ranges worth reading, from the Reading List."),
    TodoGroupSpec("reading_lists", "Reading lists to read", "folder_open", 120,
                  description="Whole Reading Lists, one item per range and source."),
    TodoGroupSpec("entities_to_investigate", "Entities to investigate", "user", 200,
                  description="People, places, organisations and concepts to look into."),
    TodoGroupSpec("concepts_to_explore", "Concepts to explore", "focus", 210,
                  description="Research-focus concepts to run through the Reading List."),
    TodoGroupSpec("evidence_to_find", "Evidence to find", "balance", 300,
                  description="Claims that need agreeing, disagreeing or counter-evidence."),
    TodoGroupSpec("claims_to_verify", "Claims to verify", "check", 310,
                  description="Statements from chat or notes to check against sources."),
    TodoGroupSpec("passages_to_follow_up", "Passages to follow up", "edit", 320,
                  description="Highlighted passages you want to come back to."),
    TodoGroupSpec("searches_to_try", "Searches to try", "search", 400,
                  description="Search-term cards you have not run yet."),
    TodoGroupSpec("reviews_to_decide", "Reviews to decide", "swap", 500,
                  description="Merge suggestions and other review decisions left for later."),
    TodoGroupSpec("notes_to_develop", "Notes to develop", "sticky_note", 600,
                  description="Notes to expand or connect."),
    TodoGroupSpec("writing", "Writing", "write", 700, description="Sections and passages to write or revise."),
    TodoGroupSpec("housekeeping", "Housekeeping", "clean", 900, collapsed=True,
                  description="Indexing, OCR and other setup you chose to do later."),
)

BUILTIN_KINDS = (
    TodoKindSpec("task", "Task", icon="todo", dedupe=lambda link: ""),
    TodoKindSpec("source_to_find", "Source to find", "sources_to_find", "books", completion=COMPLETION_SUGGEST,
                 description="A cited work; looks done once a matching source is in the project."),
    TodoKindSpec("reading_range", "Passage range", "passages_to_read", "book", completion=COMPLETION_SUGGEST,
                 description="A page range from the Reading List; looks done once you open it."),
    TodoKindSpec("reading_list", "Reading list", "reading_lists", "folder_open", container=True,
                 description="A whole Reading List; adding it again offers only its new ranges and sources."),
    TodoKindSpec("entity", "Entity", "entities_to_investigate", "user", widget_type="entity_chip"),
    TodoKindSpec("concept", "Concept", "concepts_to_explore", "focus"),
    TodoKindSpec("merge_review", "Merge decision", "reviews_to_decide", "swap", completion=COMPLETION_AUTO,
                 widget_type="merge_decision",
                 description="Done when you merge or keep the pair apart."),
    TodoKindSpec("claim", "Claim", "evidence_to_find", "balance", completion=COMPLETION_SUGGEST),
    TodoKindSpec("chat_claim", "Claim from chat", "claims_to_verify", "check"),
    TodoKindSpec("passage", "Passage", "passages_to_follow_up", "edit", widget_type="quote"),
    TodoKindSpec("search_term", "Search term", "searches_to_try", "search", completion=COMPLETION_SUGGEST,
                 widget_type="term_card"),
    TodoKindSpec("ai_result", "Saved result card", "searches_to_try", "card", widget_type="ai_payload"),
    TodoKindSpec("note", "Note", "notes_to_develop", "sticky_note"),
    TodoKindSpec("writing", "Writing", "writing", "write"),
    TodoKindSpec("housekeeping", "Housekeeping", "housekeeping", "clean", completion=COMPLETION_AUTO),
)


def register_builtins(registry: TodoRegistry) -> None:
    for group in BUILTIN_GROUPS:
        registry.register_group(group)
    for kind in BUILTIN_KINDS:
        registry.register_kind(kind)
    from core.services.todo.builtin_templates import register_builtin_templates
    register_builtin_templates(registry)
