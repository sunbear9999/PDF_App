"""The manifest records the project's subject: no research advice, no brackets, no half lines."""
import pytest

from core.services.knowledge import board_prompts
from core.services.knowledge.project_manifest import merge, overview, parse_changes


def test_reported_answer_saves_no_advice_and_no_half_line():
    answer = ("SET (Open Questions) = (What role does distillation play in the AI race?\nDefine the process\n"
              "ADD Major Topics = (Argument Development and Evidence Ordering): (Sequence the Evidence: Decide whether you "
              "should start with the performance gap, introduce compute capacity (n4, n1), and finally export controls.\n"
              "ADD Major Topics = (Quantifying the Mechanism")
    assert parse_changes(answer, 500) == ("update", [("SET", "Open Questions", "What role does distillation play in the AI race?")])


@pytest.mark.parametrize("line", [
    "ADD Major Topics = Evidence Evaluation and Credibility: Assess Causation; Evaluate Bias",
    "ADD Major Topics = Identify Rival Explanations", "ADD Open Questions = Define the metrics used to measure speed.",
    "ADD Goals = Structure your argument about chips", "ADD Goals = Address counterarguments"])
def test_advice_alone_is_nothing_new_rather_than_a_failure(line):
    assert parse_changes(line) == ("skipped", [])


@pytest.mark.parametrize("line, value", [
    ("ADD Major Topics = (Compute access) : (export controls); (chip smuggling)", "Compute access: export controls; chip smuggling"),
    ("ADD Major Topics = Compute access [M3] (n4, n1)", "Compute access"),
    ("ADD Major Topics = Large language models (LLMs)", "Large language models (LLMs)"),
    ("ADD Goals = Determine how far distillation explains China's progress", "Determine how far distillation explains China's progress"),
    ("ADD Decisions = Use only sources published after 2023", "Use only sources published after 2023")])
def test_subject_lines_are_kept_and_tidied(line, value):
    status, changes = parse_changes(line)
    assert status == "update" and changes[0][2] == value


def test_line_cut_by_the_answer_limit_is_dropped():
    whole = "ADD Major Topics = Export controls on chips\n"
    text = whole + "ADD Open Questions = How much does access to comp"
    assert len(parse_changes(text, 20)[1]) == 1 and len(parse_changes(text, 500)[1]) == 2


def test_prompt_examples_are_never_saved():
    examples = "\n".join(line for line in board_prompts.MANIFEST_SYSTEM.splitlines() if line.startswith(("SET", "ADD")))
    assert parse_changes(examples) == ("failed", [])


def test_topics_merge_and_board_claims_are_shown_to_the_model():
    manifest, shown = merge({}, parse_changes("ADD Major Topics = Export controls: chips; software")[1])
    assert manifest == {"Major Topics": ["Export controls: chips; software"]} and shown
    assert "- China relies on distillation" in overview([], [], board=["China relies on distillation"])


def test_request_lists_only_claims_and_questions_that_are_on_a_board():
    from types import SimpleNamespace as Row
    from core.engine.steps.board_proposal_steps import ManifestRequestStep

    class Project:
        db_lock = None

        def list_sources(self):
            return [{"id": "s", "title": "Chip report"}]

        def get_workspaces(self):
            return [{"id": 1, "name": "Main Board"}]

        def get_entities_for_view(self, view_id):
            return [Row(entity_type="entity.claim", properties={"text": "China relies on distillation"}),
                    Row(entity_type="entity.quote", properties={"text": "a quote"})]
    text = ManifestRequestStep._overview(Project())
    assert "Chip report" in text and "- China relies on distillation" in text and "a quote" not in text
