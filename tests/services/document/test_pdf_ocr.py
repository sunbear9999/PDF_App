"""In-place PDF OCR: only text-less pages change, and their geometry is kept.

Tesseract is replaced by a fake that returns a real text-only PDF layer, so the
overlay, rotation and save paths run for real without the engine installed.
"""
import fitz
import pytest

from core.services.document import pdf_ocr
from core.services.document.pdf_ocr import (
    CANCELLED_MESSAGE, ERROR_PREFIX, MAX_OCR_PIXELS, OVERLAY, RASTER, SKIP,
    plan_page, render_scale, run_pdf_ocr, tesseract_dpi,
)

RECOGNISED = "Recognised scanned words"
PROSE = ("The court held that the statute applies to every agency decision made after "
         "the effective date, and the record supports that reading in full.")


def _fake_tesseract(job, mode, _cmd):
    if mode != "pdf":
        return RECOGNISED
    layer = fitz.open()
    page = layer.new_page(width=300, height=400)
    page.insert_text((20, 40), RECOGNISED, fontsize=12, render_mode=3)  # invisible, like Tesseract
    data = layer.tobytes()
    layer.close()
    return data


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setattr(pdf_ocr, "ocr_engine_status",
                        lambda: {"ready": True, "path": "/usr/bin/tesseract", "error": ""})
    monkeypatch.setattr(pdf_ocr, "_tesseract", _fake_tesseract)


def _image(page):
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 30, 40), 0)
    pix.clear_with(210)
    page.insert_image(page.rect, pixmap=pix)


def _book(tmp_path, rotate_scan=0):
    doc = fitz.open()
    text_page = doc.new_page()
    text_page.insert_textbox(fitz.Rect(50, 50, 550, 400), PROSE, fontsize=11)
    scan = doc.new_page(width=500, height=700)
    _image(scan)
    if rotate_scan:
        scan.set_rotation(rotate_scan)
    path = tmp_path / "book.pdf"
    doc.save(path)
    doc.close()
    return str(path)


def test_only_text_less_pages_are_planned(tmp_path):
    with fitz.open(_book(tmp_path)) as doc:
        assert [plan_page(page) for page in doc] == [SKIP, OVERLAY]


def test_pdf_mode_adds_invisible_text_and_keeps_pages(tmp_path, engine):
    source, output = _book(tmp_path), str(tmp_path / "out.pdf")
    progress = []
    text = run_pdf_ocr(source, mode="pdf", save_path=output,
                       progress_callback=lambda cur, tot: progress.append((cur, tot)))
    assert not text.startswith(ERROR_PREFIX)
    with fitz.open(source) as before, fitz.open(output) as after:
        assert after.page_count == before.page_count
        for old, new in zip(before, after):
            assert new.rect == old.rect
        assert after[0].get_text().strip() == before[0].get_text().strip()
        assert RECOGNISED in after[1].get_text()
        assert after[1].get_images()  # original scan image kept
    assert progress[-1] == (2, 2)


def test_rotated_scan_keeps_its_rotation(tmp_path, engine):
    source, output = _book(tmp_path, rotate_scan=90), str(tmp_path / "out.pdf")
    run_pdf_ocr(source, mode="pdf", save_path=output)
    with fitz.open(output) as after:
        assert after[1].rotation == 90
        assert RECOGNISED in after[1].get_text()


def test_text_mode_uses_existing_text_for_good_pages(tmp_path, engine):
    text = run_pdf_ocr(_book(tmp_path), mode="text")
    assert "statute applies" in text and RECOGNISED in text


def test_visible_garbled_text_is_rasterised():
    doc = fitz.open()
    page = doc.new_page()
    page.insert_textbox(fitz.Rect(50, 50, 550, 400), "#$% &*( )_+ !@# $%^ &*( )_+ {}| :<> ?~` " * 3)
    assert plan_page(page) == RASTER


def test_cancel_and_missing_engine_are_reported(tmp_path, engine, monkeypatch):
    assert run_pdf_ocr(_book(tmp_path), mode="text", cancel_check=lambda: True) == CANCELLED_MESSAGE
    monkeypatch.setattr(pdf_ocr, "ocr_engine_status",
                        lambda: {"ready": False, "path": "", "error": "Tesseract is not installed."})
    assert run_pdf_ocr(_book(tmp_path), mode="text") == ERROR_PREFIX + "Tesseract is not installed."


def _scan_placed_at_72_dpi(width_px, height_px):
    """Like a phone/book scan: page size equals the image's pixel size in points."""
    doc = fitz.open()
    page = doc.new_page(width=width_px, height=height_px)
    pix = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, width_px, height_px), 0)
    pix.clear_with(230)
    page.insert_image(page.rect, pixmap=pix)
    return doc, page


def test_huge_scanned_pages_render_at_native_size_not_300_dpi():
    # book.pdf: 2134 x 3265 px pages that are "30 x 45 inches". At 300 DPI
    # each page was a 121 MP image and four of them froze a 7 GB machine.
    doc, page = _scan_placed_at_72_dpi(2134, 3265)
    scale = render_scale(page)
    assert scale == pytest.approx(1.0)
    assert page.rect.width * page.rect.height * scale * scale <= MAX_OCR_PIXELS
    assert 250 <= tesseract_dpi(page, scale) <= 320
    doc.close()


def test_pixel_cap_and_low_resolution_floor():
    doc = fitz.open()
    poster = doc.new_page(width=2400, height=3400)  # vector page, no image
    scale = render_scale(poster)
    assert poster.rect.width * poster.rect.height * scale * scale <= MAX_OCR_PIXELS * 1.001
    letter = doc.new_page(width=612, height=792)  # a low-resolution 300x400 px scan
    letter.insert_image(letter.rect, pixmap=fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 300, 400), 0))
    assert max(letter.rect.width, letter.rect.height) * render_scale(letter) >= 2199
    doc.close()


def test_a_failed_page_is_reported_and_the_rest_still_finish(tmp_path, engine, monkeypatch):
    calls = {"count": 0}

    def flaky(job, mode, cmd):
        calls["count"] += 1
        if job.index == 2:
            raise RuntimeError("Tesseract process timeout")
        return _fake_tesseract(job, mode, cmd)
    monkeypatch.setattr(pdf_ocr, "_tesseract", flaky)
    doc = fitz.open()
    for _ in range(3):
        _image(doc.new_page())
    source = tmp_path / "three.pdf"
    doc.save(source)
    doc.close()
    report = {}
    output = str(tmp_path / "out.pdf")
    text = run_pdf_ocr(str(source), mode="pdf", save_path=output, report=report)
    assert not text.startswith(ERROR_PREFIX)
    assert report["failed_pages"] == [3]
    with fitz.open(output) as after:
        assert RECOGNISED in after[0].get_text() and RECOGNISED not in after[2].get_text()


def test_every_page_failing_is_an_error(tmp_path, engine, monkeypatch):
    monkeypatch.setattr(pdf_ocr, "_tesseract", lambda *_: (_ for _ in ()).throw(RuntimeError("boom")))
    text = run_pdf_ocr(_book(tmp_path), mode="pdf", save_path=str(tmp_path / "o.pdf"))
    assert text.startswith(ERROR_PREFIX) and "boom" in text
