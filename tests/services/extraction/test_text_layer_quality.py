"""Text-layer check that gates intelligence on scanned or garbled PDFs."""
import fitz

from core.services.extraction.text_layer_quality import (
    assess_pdf_text_layer, sample_page_indexes, text_is_garbled,
)

PROSE = ("The court held that the statute applies to every agency decision made after "
         "the effective date, and the record supports that reading in full.")


def _image_page(doc):
    page = doc.new_page()
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 40), 0)
    pix.clear_with(200)
    page.insert_image(page.rect, pixmap=pix)
    return page


def _text_page(doc, text=PROSE):
    page = doc.new_page()
    page.insert_textbox(fitz.Rect(50, 50, 550, 400), text, fontsize=11)
    return page


def _save(tmp_path, build, name="doc.pdf"):
    doc = fitz.open()
    build(doc)
    path = tmp_path / name
    doc.save(path)
    doc.close()
    return str(path)


def test_scanned_pdf_needs_ocr(tmp_path):
    path = _save(tmp_path, lambda doc: [_image_page(doc) for _ in range(5)])
    report = assess_pdf_text_layer(path)
    assert report.needs_ocr
    assert len(report.image_only_pages) == 5
    assert "scanned images" in report.summary()
    assert report.to_metadata()["reason"] == "needs_ocr"


def test_text_pdf_passes(tmp_path):
    path = _save(tmp_path, lambda doc: [_text_page(doc) for _ in range(4)])
    report = assess_pdf_text_layer(path)
    assert not report.needs_ocr
    assert not report.image_only_pages and not report.garbled_pages


def test_few_scanned_pages_do_not_block_a_text_document(tmp_path):
    def build(doc):
        for _ in range(9):
            _text_page(doc)
        _image_page(doc)  # e.g. one photographed figure page
    report = assess_pdf_text_layer(_save(tmp_path, build))
    assert report.image_only_pages == [9]
    assert not report.needs_ocr


def test_blank_pages_are_ignored_but_all_blank_needs_ocr(tmp_path):
    def build(doc):
        _text_page(doc)
        doc.new_page()
    assert not assess_pdf_text_layer(_save(tmp_path, build, "a.pdf")).needs_ocr
    blank = assess_pdf_text_layer(_save(tmp_path, lambda doc: doc.new_page(), "b.pdf"))
    assert blank.needs_ocr and "none of the" in blank.summary()


def test_garbled_text_is_detected():
    assert text_is_garbled("�" * 40 + " abc")
    assert text_is_garbled("#$% &*( )_+ !@# $%^ &*( )_+ {}| :<> ?~` 123 #$% &*(")
    assert not text_is_garbled(PROSE)


def test_long_documents_are_sampled_evenly():
    pages = sample_page_indexes(424)
    assert len(pages) <= 40 and pages[0] == 0 and pages[-1] == 423
    assert sample_page_indexes(12) == list(range(12))


def test_unreadable_file_reports_error_not_ocr(tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"not a pdf")
    report = assess_pdf_text_layer(str(path))
    assert report.error and not report.needs_ocr
