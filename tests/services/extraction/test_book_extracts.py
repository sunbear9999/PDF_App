"""Evaluation chapter samples preserve evidence and reproduce exactly."""
import hashlib

import fitz

from tools.extraction_eval.book_extracts import build


def test_extract_preserves_selected_navigation_and_is_reproducible(tmp_path):
    source = tmp_path / "source.pdf"
    with fitz.open() as pdf:
        for i in range(6):
            pdf.new_page().insert_text((72, 100), f"Page {i}: An original paragraph.")
        pdf.set_page_labels([{"startpage": 0, "style": "r"},
                             {"startpage": 2, "style": "D", "firstpagenum": 10}])
        pdf.set_toc([[1, "Omitted parent", 2], [2, "Selected chapter", 3, 100],
                     [1, "Selected notes", 5, 100]])
        for target, y in [(2, 120), (1, 150)]:
            pdf[0].insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(72, y, 150, y+15),
                                "page": target, "to": fitz.Point(72, 100)})
        pdf[2].insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(72, 120, 150, 135),
                            "page": 4, "to": fitz.Point(72, 100)})
        pdf[4].insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(72, 120, 150, 135),
                            "uri": "https://example.org/reference"})
        pdf.save(source)
    spec = {"extracts": [{"name": "sample.pdf", "pages": {
        "contents": [0, 0], "chapter": [2, 2], "notes": [4, 4], "works_cited": [5, 5]}}]}
    first = build(source, tmp_path / "first", spec)[0]
    original_hash = hashlib.sha256(first.read_bytes()).hexdigest()
    second = build(source, tmp_path / "second", spec)[0]
    assert hashlib.sha256(second.read_bytes()).hexdigest() == original_hash
    build(source, tmp_path / "first", spec)
    assert hashlib.sha256(first.read_bytes()).hexdigest() == original_hash
    with fitz.open(first) as sample, fitz.open(source) as original:
        assert len(sample) == 4
        for new, old in enumerate([0, 2, 4, 5]):
            assert sample[new].get_text() == original[old].get_text()
            assert sample[new].get_label() == original[old].get_label()
        assert len(sample[0].get_links()) == 1  # omitted target is not silently remapped
        assert sample[0].get_links()[0]["page"] == 1
        assert sample[1].get_links()[0]["page"] == 2
        assert sample[2].get_links()[0]["uri"] == "https://example.org/reference"
        assert sample.get_toc() == [[1, "Selected chapter", 2], [1, "Selected notes", 3]]
        assert sample.get_toc(simple=False)[0][3]["to"] == fitz.Point(72, 100)
