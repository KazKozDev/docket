"""PDFium is not thread-safe, and docket reads PDFs from several threads:
batch workers, HTTP requests, the desktop preview."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from docket import pdf

SCAN = Path(__file__).resolve().parent.parent / "eval" / "golden_dataset" / "bank_statement_2p_scan.pdf"


def test_only_one_thread_is_inside_pdfium(monkeypatch):
    real = pdf.pdfium.PdfDocument
    guard = threading.Lock()
    open_now, peak = 0, 0

    class Tracked(real):
        def __init__(self, *args, **kwargs):
            nonlocal open_now, peak
            with guard:
                open_now += 1
                peak = max(peak, open_now)
            time.sleep(0.01)
            super().__init__(*args, **kwargs)

        def close(self, *args, **kwargs):
            nonlocal open_now
            super().close(*args, **kwargs)
            with guard:
                open_now -= 1

    monkeypatch.setattr(pdf.pdfium, "PdfDocument", Tracked)

    def work(n: int):
        return pdf.page_count(SCAN) if n % 2 else pdf.render_page(SCAN, 0, 36).size

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(work, range(12)))

    assert results[1] == 2
    assert peak == 1
