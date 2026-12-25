import pytest

from tools.extraction_eval.argument_sheets import merge_gold, units_to_items


def _row(n, role, unit="", **extra):
    return {"row": str(n), "page": "1", "your_role": role, "unit": unit, "sentence": f"Sentence {n}.",
            "note": "", **extra}


def test_rows_sharing_a_unit_become_one_item_with_relations_and_attribution():
    rows = [_row(1, "evidence", "U1", attributed_to="IEA", relates_to="supports:U3;limits:T1"),
            _row(2, "evidence", "U1"), _row(3, "none"), _row(4, "claim")]
    items = units_to_items(rows)
    assert [i["label"] for i in items] == ["evidence", "claim"]
    assert items[0]["parts"] == [{"text": "Sentence 1.", "page": 1}, {"text": "Sentence 2.", "page": 1}]
    assert items[0]["attrs"]["relates_to"] == [{"type": "supports", "unit": "U3"}, {"type": "limits", "unit": "T1"}]
    assert items[0]["attrs"]["attributed_to"] == "IEA" and items[1]["attrs"]["unit"] == "row4"


def test_anchored_rows_use_exact_spans():
    rows = [_row(1, "limitation", "U1"), _row(2, "limitation", "U1")]
    for index, row in enumerate(rows):
        row["_spans"] = [{"page": 1, "block_id": "b", "char_start": index * 10, "char_end": index * 10 + 9}]
    item = units_to_items(rows)[0]
    assert len(item["source_spans"]) == 2 and "parts" not in item and item["attrs"]["sheet_text"]


def test_relations_by_row_number_resolve_to_the_target_unit():
    rows = [_row(1, "claim", "U1"), _row(2, "claim", "U1"), _row(3, "evidence", "U2", relates_to="supports:r1")]
    assert units_to_items(rows)[1]["attrs"]["relates_to"] == [{"type": "supports", "unit": "U1"}]


def _gold(page, text):
    return {"source": "paper.pdf", "sha256": "abc", "status": "adjudicated",
            "coverage": {"argument_unit": [page]},
            "items": [{"kind": "argument_unit", "label": "claim", "status": "adjudicated",
                       "text": text, "page": page}]}


def test_disjoint_annotation_batches_append_and_reimport_is_idempotent():
    first, second = _gold(1, "First."), _gold(4, "Second.")
    merged = merge_gold(first, second)
    assert merged["coverage"]["argument_unit"] == [1, 4]
    assert [item["text"] for item in merged["items"]] == ["First.", "Second."]
    assert merge_gold(merged, second) == merged


def test_overlapping_annotation_batch_requires_explicit_replacement():
    with pytest.raises(SystemExit, match="already includes pages"):
        merge_gold(_gold(1, "Old."), _gold(1, "Corrected."))
    merged = merge_gold(_gold(1, "Old."), _gold(1, "Corrected."), replace_covered_pages=True)
    assert [item["text"] for item in merged["items"]] == ["Corrected."]
