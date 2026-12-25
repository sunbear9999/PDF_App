"""Selected cards as short text, and a model's suggested changes read back and checked."""
import pytest

from core.models.workspace_models import EdgeModel, NodeModel, WorkspaceModel
from core.ontology.registry import OntologyRegistry
from core.services.knowledge import board_card_text, board_prompts, board_type_guide
from core.services.knowledge.board_proposals import NOT_FOUND_NOTE, Reader, is_empty
from core.utils.context_budget import estimate_tokens

QUOTE = "Turnout rose by six points in the cities that adopted ranked ballots."
PASSAGES = [{"label": "S1", "text": f"The study covers ten years.\n{QUOTE} Costs did not change.", "artifact_id": "p1",
             "source_id": "s", "source_type": "pdf", "doc_name": "Turnout.pdf", "page": 8, "source_locator": {"page": 8}}]


@pytest.fixture(scope="module")
def registry():
    return OntologyRegistry()


def card(node_id, text, entity="entity.claim", quote="", **props):
    return NodeModel(id=node_id, quote=quote, note=text, color="#111111", is_custom=not quote, x=0, y=0, width=1, height=1,
                     entity_type=entity, entity_properties={"text": quote or text, "note_text": text, **props})


@pytest.fixture
def board():
    return WorkspaceModel(workspace_id=2, nodes=[
        card("claim-1", "Ranked ballots raise turnout.", argument_role="thesis"),
        card("quote-1", "Main result", "entity.quote", quote="Turnout rose in every city.", doc_name="Turnout.pdf"),
        card("far", "Young voters face longer lines.", "entity.finding")],
        edges=[EdgeModel(id="e", source="quote-1", target="claim-1", label="supports", color="#888888", weight=1, relation_type="relation.supports")])


def read(registry, board, text, editable=("n1", "n2"), locked=()):
    ids = {"n1": "claim-1", "n2": "quote-1", "b1": "far"}
    return Reader(registry, id_map=ids, editable=editable, text_locked=locked, passages=PASSAGES, model=board,
                  workspace_id=2).read(text)


def test_cards_carry_type_fields_source_and_links_in_few_words(registry, board):
    shown = board_card_text.render(board, ["claim-1", "quote-1"], registry, 500)
    assert "n1 claim" in shown.text and "thesis" in shown.text and "n2 supports n1" in shown.text
    assert "(Turnout.pdf)" in shown.text and "Young voters" not in shown.text
    assert estimate_tokens(shown.text) < 90


def test_many_cards_are_shortened_before_any_is_left_out(registry):
    nodes = [card(f"c{i}", f"Idea {i} " + "with a long explanation " * 20) for i in range(30)]
    roomy = board_card_text.render(WorkspaceModel(1, nodes), [n.id for n in nodes], registry, 2500)
    tight = board_card_text.render(WorkspaceModel(1, nodes), [n.id for n in nodes], registry, 400)
    assert len(roomy.id_map) == 30 and roomy.shortened and not roomy.left_out
    assert estimate_tokens(tight.text) <= 420 and f"({tight.left_out} more selected cards" in tight.text


def test_type_guide_lists_types_and_fields_and_stays_small(registry):
    guide = board_type_guide.guide(registry)
    assert "claim:" in guide and "argument_role=" in guide and "supports" in guide
    assert "chart:" not in guide and len(guide) < 2000


def test_cards_fields_quotes_and_links_are_read_with_their_real_types(registry, board):
    result = read(registry, board, """PLAN
- Back the claim with a figure.
CARDS
a1 | counterargument | Costs may still rise in small towns. | stance=con; made_up=1
a2 | quote | S1 | Turnout rose by six points … adopted ranked ballots. | The size of the effect
LINKS
a2 | supports | n1 | measured
a1 | contradicts | n1 |
a1 | supports | a9 |""")
    counter, quote = result["cards"]
    assert counter["type"] == "entity.claim" and "made_up" not in counter["fields"]
    assert quote["text"] == QUOTE and quote["source"]["artifact_id"] == "p1" and quote["note"] == "The size of the effect"
    assert [(link["type"], link["target"]) for link in result["links"]] == [
        ("relation.supports", "claim-1"), ("relation.contradicts", "claim-1")]
    assert result["dropped"] == 1 and result["workspace_id"] == 2 and result["plan"] and not is_empty(result)


def test_invented_quote_is_never_shown_as_a_quote(registry, board):
    result = read(registry, board, "CARDS\na1 | quote | S1 | Every voter loved the new ballot design | proof")
    assert result["cards"][0]["type"] == "entity.text" and result["cards"][0]["check"] == NOT_FOUND_NOTE


def test_near_copy_gets_the_sources_wording(registry, board):
    result = read(registry, board, "CARDS\na1 | quote | S1 | Turnout rose by five points in the cities that adopted ranked ballots. | x")
    assert result["cards"][0]["text"] == QUOTE and result["cards"][0]["corrected"]


def test_edits_touch_only_cards_shown_in_full_and_never_a_quotes_words(registry, board):
    text = ("CARDS\nn1 | edit | text=Ranked ballots raise turnout by six points.; stance=pro\n"
            "n2 | edit | text=Different words; note=Shows the size\nb1 | edit | text=Changed")
    result = read(registry, board, text)
    first, second = result["edits"]
    assert first["before"]["text"] == "Ranked ballots raise turnout." and first["after"]["stance"] == "pro"
    assert second["after"] == {"note": "Shows the size"} and result["dropped"] == 1
    locked = read(registry, board, text, locked=("n1",))
    assert "text" not in locked["edits"][0]["after"]


def test_layout_slips_of_a_small_model_lose_nothing(registry, board):
    result = read(registry, board, f"""CARDS
n1 | edit | Ranked ballots raise turnout where workshops are held. | stance=pro
n2 | quote | [S1] | {QUOTE} | Shows the size
a1 | finding | Costs did not change. | finding
LINKS
n2 | supports | n1 |""")
    assert result["edits"][0]["after"] == {"text": "Ranked ballots raise turnout where workshops are held.", "stance": "pro"}
    quote = result["cards"][0]
    assert quote["text"] == QUOTE and result["links"][0]["source"] == quote["id"] and result["links"][0]["target"] == "claim-1"
    assert all(card["note"] != "finding" for card in result["cards"])


def test_new_cards_may_have_any_name_the_links_use(registry, board):
    result = read(registry, board, """CARDS
s1_finding | finding | Workshops explain the change in turnout. | finding
next_question | question | Does it last? | status=open
LINKS
s1_finding | supports | n1 | the cause
next_question | blocks | s1_finding | not studied
s1_finding | supports | unknown_card |""")
    assert [card["type"] for card in result["cards"]] == ["entity.finding", "entity.question"]
    assert len(result["links"]) == 2 and result["links"][0]["target"] == "claim-1" and result["dropped"] == 1


def test_a_missing_type_column_is_filled_from_the_line(registry, board):
    result = read(registry, board, "CARDS\ns1_note | Workshops explain the change in turnout. | finding\n"
                                   "b2_question | Do the gains last beyond one election? | status=open")
    finding, question = result["cards"]
    assert (finding["type"], finding["text"]) == ("entity.finding", "Workshops explain the change in turnout.")
    assert question["type"] == "entity.question" and question["fields"]["status"] == "open"


def test_example_and_duplicate_cards_are_not_suggested_again(registry, board):
    example = next(iter(sorted(board_prompts.EXAMPLE_TEXTS, key=len, reverse=True)))
    result = read(registry, board, f"CARDS\na1 | claim | {example}\na2 | claim | Ranked ballots raise turnout.\n"
                                   "a3 | gap | No data on small towns.\nLINKS\na3 | blocks | a2 |")
    assert [c["type"] for c in result["cards"]] == ["entity.gap"]
    assert result["links"][0]["target"] == "claim-1"


def test_empty_or_unusable_output_suggests_nothing(registry, board):
    for text in ("", "I cannot help with that.", "PLAN\n- think\nCARDS\nLINKS"):
        assert is_empty(read(registry, board, text))
