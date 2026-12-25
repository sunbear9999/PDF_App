"""Check page-coordinate parity across headers, columns, and rotation."""
from dataclasses import replace

import fitz
import pytest

from core.services.extraction.pdf_layout_parser import PDFLayoutParser
from core.services.extraction.raster_markers import PdfMarkerImages
from tools.extraction_eval.ingestion_profile import Profile
from tools.extraction_eval.marker_profile import OriginalPage, ReusedPage


def _fixture(tmp_path, rotation):
    path = tmp_path / f"column-notes-{rotation}.pdf"
    with fitz.open() as document:
        page = document.new_page(width=480, height=640)
        page.insert_text((60, 27), "Header 7", fontsize=12)
        page.insert_text((25, 521), "Left footnote 12", fontsize=9)
        page.insert_text((260, 521), "Right footnote 23", fontsize=9)
        page.set_rotation(rotation)
        document.save(path)
    return path, PDFLayoutParser().parse(str(path), "fixture")


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_display_reuse_preserves_marker_crop_and_abstention(tmp_path, rotation):
    path, blocks = _fixture(tmp_path, rotation)
    upright, upright_blocks = _fixture(tmp_path, 0)
    stock = OriginalPage(str(upright))
    raw_blocks = {block.block_id: block for block in upright_blocks}
    reused = PdfMarkerImages(str(path))
    try:
        assert any("Header" in block.exact_text for block in blocks)
        assert any("Left footnote" in block.exact_text for block in blocks)
        assert any("Right footnote" in block.exact_text for block in blocks)
        for block in blocks:
            for start, ch in enumerate(block.exact_text):
                if ch.isdigit():
                    original = stock.crop(raw_blocks[block.block_id], start, start + 1)
                    optimized = reused.crop(block, start, start + 1)
                    assert (original is None) == (optimized is None)
                    if original is not None:
                        assert original.size == optimized.size
                        assert original.tobytes() == optimized.tobytes()
        stale = replace(blocks[0], exact_text="unrelated replacement")
        assert reused.crop(stale, 0, 1) is None
    finally:
        reused.close()
        stock.close()


def test_page_raster_respects_memory_cap(tmp_path, monkeypatch):
    from tools.extraction_eval import marker_profile

    monkeypatch.setattr(marker_profile, "MAX_PAGE_PIXELS", 1)
    path, blocks = _fixture(tmp_path, 0)
    images = ReusedPage(str(path), Profile(), full_page=True)
    try:
        for block in blocks:
            start = next(i for i, ch in enumerate(block.exact_text) if ch.isdigit())
            assert images.crop(block, start, start + 1) is not None
            assert images.raster is None
    finally:
        images.close()


def test_production_abstains_before_allocating_an_oversize_crop(tmp_path, monkeypatch):
    from core.services.extraction import raster_markers

    monkeypatch.setattr(raster_markers, "MAX_CROP_PIXELS", 1)
    path, blocks = _fixture(tmp_path, 0)
    with fitz.open(path) as control:
        assert len(control) == 1
    images = PdfMarkerImages(str(path))
    try:
        block = blocks[0]
        start = next(i for i, ch in enumerate(block.exact_text) if ch.isdigit())
        assert images.crop(block, start, start + 1) is None
    finally:
        images.close()
