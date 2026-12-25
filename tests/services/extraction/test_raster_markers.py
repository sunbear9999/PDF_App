from types import SimpleNamespace

from PIL import Image, ImageDraw

from core.models.extraction_models import BibliographyEntry, DocumentBlock, ExtractionProvenance
from core.services.extraction import raster_marker_citations as citations
from core.services.extraction import raster_markers
from core.services.extraction.raster_markers import MarkerCandidate, _vote, candidates, isolate


def _block(text, page=3, index=1):
    block = DocumentBlock(f"d_p{page}_b{index}", "d", page, "paragraph", text, text)
    block.provenance = ExtractionProvenance("pdf", "1", "pymupdf", "ocr_layer", 0.8)
    block.structure = {"region": "body"}
    return block


def test_candidates_skip_closing_quotes_decimals_and_born_digital_text():
    block = _block("He said “home.” Then colonial Ebtun.* and cah.° in Table 8.1 too, sobrino.\" end")
    assert [c.glyphs for c in candidates(block)] == ["*", "°", '"']
    born_digital = _block("colonial Ebtun.* here")
    born_digital.provenance = ExtractionProvenance("pdf", "1", "pymupdf", "layout", 1.0)
    assert candidates(born_digital) == []


def test_isolation_drops_the_word_tail_and_the_line_above():
    image = Image.new("L", (120, 60), 255)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 30, 12, 55), fill=0)        # tail of the previous letter, touching the left edge
    draw.rectangle((40, 0, 70, 6), fill=0)         # descender of the line above, touching the top
    draw.rectangle((30, 12, 38, 34), fill=0)       # "1"
    draw.rectangle((42, 12, 52, 34), fill=0)       # "0"
    draw.rectangle((95, 10, 103, 50), fill=0)      # next word, far right
    marker = isolate(image)
    assert marker is not None and marker.size == (23 + 2 * raster_markers.PAD, 23 + 2 * raster_markers.PAD)


def test_two_of_three_readings_must_agree():
    assert _vote(["10", "10", ""]) == 10
    assert _vote(["7", "1", ""]) is None
    assert _vote(["", "", ""]) is None and _vote(["1234", "1234", "1234"]) is None


def _note(number, scope="endnotes:1"):
    note = BibliographyEntry(entry_id=f"n{number}", doc_id="d", raw_text=f"{number}. A note.",
                             citation_style="footnote", reference_number=str(number))
    note.normalized_keys = {"scope": scope, "scope_kind": "chapter"}
    return note


def _run(monkeypatch, found, notes):
    monkeypatch.setattr(citations, "recover", lambda *a, **k: found)
    blocks = sorted({id(c.block): c.block for c in found}.values(), key=lambda b: b.block_id)
    return citations.recover_markers(blocks, "d", [], notes, images=None, tesseract="tesseract")


def test_only_unclaimed_notes_in_increasing_order_and_text_digits_win(monkeypatch):
    block = _block("a.* b.° c.! d.12 e.” f.78")
    raw = [("*", 4), ("°", 9), ("!", 6), ("12", 7), ("”", 4), ("78", 28)]
    found, cursor = [], 0
    for glyphs, number in raw:
        start = block.exact_text.index(glyphs, cursor)
        cursor = start + len(glyphs)
        found.append(MarkerCandidate(block, start, cursor, glyphs, number=number))
    markers, unreadable = _run(monkeypatch, found, [_note(n) for n in (4, 6, 9, 12, 28)])
    assert [m.numeric_keys[0] for m in markers] == ["4", "6", "12", "28"]   # 9 breaks the order; 12 from text
    reasons = {u["glyphs"]: u["reason"] for u in unreadable}
    assert reasons == {"°": "out_of_order", "”": "out_of_order"}       # a second reading of note 4


def test_a_note_already_held_by_a_text_layer_marker_is_not_claimed_again(monkeypatch):
    from core.models.extraction_models import InTextCitation, SourceLocation
    block = _block("first.4 and later.*")
    held = InTextCitation("c1", "d", "4", citation_type="superscript", numeric_keys=["4"],
                          location=SourceLocation("d", 3, 6, 7, block_id=block.block_id))
    star = block.exact_text.index("*")
    monkeypatch.setattr(citations, "recover", lambda *a, **k: [MarkerCandidate(block, star, star + 1, "*", number=4)])
    markers, unreadable = citations.recover_markers([block], "d", [held], [_note(4)], images=None, tesseract="t")
    assert markers == [held] and unreadable[0]["reason"] == "claimed"
