"""Schema and error-handling tests for the YAML Guided Research Walkthrough copy file."""
import yaml

from core.help.walkthrough_loader import (
    DEFAULT_WALKTHROUGH_PATH,
    load_research_walkthrough,
    validate_walkthrough_data,
)

KNOWN_WALKTHROUGH_TARGETS = {
    "toolbar.project_btn",
    "toolbar.help_btn",
    "toolbar.prompt_editor_btn",
    "toolbar.tag_manager_btn",
    "toolbar.research_btn",
    "toolbar.workspace_btn",
    "toolbar.essays_btn",
    "toolbar.intelligence_btn",
    "toolbar.other_tools_btn",
    "dock.research",
    "dock.notes",
    "dock.workspace",
    "dock.intelligence",
    "dock.essays",
    "dock.scratchpads",
    "dock.source_viewer",
    "dock.explorer",
    "research.search_tab",
    "search.manual_bar",
    "search.manual_input",
    "search.input_goal",
    "search.btn_generate",
    "search.term_count_slider",
    "intelligence.on_this_page",
    "intelligence.reading_list",
    "reading_list.concepts",
    "reading_list.run_btn",
    "reading_list.results",
    "analysis.run_button",
    "analysis.template_selector",
    "dock.research.blueprint_editor",
}


def test_builtin_walkthrough_yaml_is_valid():
    with open(DEFAULT_WALKTHROUGH_PATH, "r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)

    errors = validate_walkthrough_data(raw, known_targets=KNOWN_WALKTHROUGH_TARGETS)
    assert errors == []

    spec = load_research_walkthrough()
    assert spec.errors == []
    assert len(spec.steps) >= 10
    step_ids = [s.id for s in spec.steps]
    assert "intro" in step_ids
    assert "discover_concepts" in step_ids
    assert "hunt_contradictions" in step_ids
    assert "read_iterate" in step_ids
    assert "draft_verify" in step_ids
    assert "not write the paper for you" in spec.disclaimer.lower()

    # Step 2 must clearly expose both manual and AI interactive hooks
    search_step = next(s for s in spec.steps if s.id == "search_terms")
    hook_ids = {h.id for h in search_step.hooks}
    assert {"show_manual_search", "show_ai_slider", "show_ai_goal"}.issubset(hook_ids)
    assert next(h for h in search_step.hooks if h.id == "show_ai_goal").ai_only is True
    assert next(h for h in search_step.hooks if h.id == "show_manual_search").ai_only is False


def test_validator_rejects_bad_hooks():
    bad = {
        "id": "bad.hooks",
        "title": "Bad",
        "disclaimer": "Disclaimer",
        "labels": {},
        "steps": [
            {
                "id": "s1",
                "short_title": "S1",
                "title": "Step 1",
                "body": "Text",
                "hooks": [
                    {"id": "h1", "label": "One", "target_id": "missing.id"},
                    {"id": "h1", "label": "Dup", "target_id": "toolbar.project_btn",
                     "before_actions": [{"type": "eval"}]},
                ],
            }
        ],
    }
    errors = validate_walkthrough_data(bad, known_targets=KNOWN_WALKTHROUGH_TARGETS)
    assert any("unknown target_id 'missing.id'" in e for e in errors)
    assert any("duplicate hook id 'h1'" in e for e in errors)
    assert any("unapproved type" in e for e in errors)


def test_validator_rejects_unapproved_action_and_unknown_target():
    bad = {
        "id": "bad.walkthrough",
        "title": "Bad",
        "disclaimer": "Disclaimer",
        "labels": {},
        "steps": [
            {
                "id": "s1",
                "short_title": "S1",
                "title": "Step 1",
                "body": "Text",
                "target_id": "nonexistent.anchor",
                "before_actions": [{"type": "eval_python", "code": "1+1"}],
                "checklist": [
                    {"id": "c1", "label": "One"},
                    {"id": "c1", "label": "Duplicate"},
                ],
            }
        ],
    }
    errors = validate_walkthrough_data(bad, known_targets=KNOWN_WALKTHROUGH_TARGETS)
    assert any("unapproved type" in e for e in errors)
    assert any("unknown target_id" in e for e in errors)
    assert any("duplicate checklist id" in e for e in errors)


def test_loader_returns_fallback_for_missing_or_malformed_file(tmp_path):
    missing = load_research_walkthrough(str(tmp_path / "does_not_exist.yaml"))
    assert missing.errors
    assert len(missing.steps) == 1

    broken = tmp_path / "broken.yaml"
    broken.write_text("title: [unclosed\n", encoding="utf-8")
    spec = load_research_walkthrough(str(broken))
    assert spec.errors
    assert len(spec.steps) == 1
