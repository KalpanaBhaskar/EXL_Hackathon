"""OCR fallback for scanned PDF pages using pytesseract when Tesseract binary is available."""

from __future__ import annotations

import shutil
from typing import Any

from common.logging_utils import get_logger

logger = get_logger(__name__)


def is_tesseract_available() -> bool:
    if shutil.which("tesseract") is None:
        return False
    try:
        import pytesseract  # noqa: F401
        return True
    except ImportError:
        return False


def ocr_pdf_page(fitz_page: Any, dpi: int = 200) -> str:
    """Rasterize a PyMuPDF page and run Tesseract OCR if available; otherwise return empty string."""
    if not is_tesseract_available():
        logger.debug("Tesseract binary not available; skipping OCR fallback", extra={"stage": "parsing"})
        return ""
    try:
        import io

        import pytesseract
        from PIL import Image

        pix = fitz_page.get_pixmap(dpi=dpi)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        return (pytesseract.image_to_string(img) or "").strip()
    except Exception as exc:
        logger.warning("OCR page failed", extra={"stage": "parsing", "extra_data": {"error": str(exc)}})
        return ""
