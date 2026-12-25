"""Viewer page renders stay under the pixel cap without changing page geometry."""
import fitz
from PySide6.QtWidgets import QApplication

from core.render_worker import MAX_PAGE_PIXELS, page_pixel_ratio, render_page_image

APP = QApplication.instance() or QApplication([])


def test_normal_pages_keep_full_resolution():
    rect = fitz.Rect(0, 0, 612, 792)
    assert page_pixel_ratio(rect, 1.5, 2.0) == 2.0


def test_huge_scanned_page_is_capped_but_displays_at_the_same_size():
    doc = fitz.open()
    page = doc.new_page(width=2134, height=3265)   # book.pdf: a scan placed at 72 DPI
    image = render_page_image(page, 1.5, 2.0)
    assert image.width() * image.height() <= MAX_PAGE_PIXELS * 1.01
    # Displayed size (pixels / ratio) still equals page points × zoom.
    assert abs(image.width() / image.devicePixelRatio() - 2134 * 1.5) < 2
    assert abs(image.height() / image.devicePixelRatio() - 3265 * 1.5) < 2
    doc.close()
