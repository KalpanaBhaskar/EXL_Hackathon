"""PDF policy parser using PyMuPDF (fitz) with pdfplumber table extraction and OCR fallback."""

from __future__ import annotations

import re
from pathlib import Path

import fitz
import pdfplumber

from common.logging_utils import get_logger
from parsing.html_parser import ParsedBlock
from parsing.ocr_fallback import ocr_pdf_page

logger = get_logger(__name__)

MIN_CHARS_FOR_NATIVE_TEXT = 40


def _looks_like_heading(line: str) -> bool:
    s = line.strip()
    if not s or len(s) > 120:
        return False
    if re.match(r"^(?:\d+(?:\.\d+)*\.?\s+)?[A-Z][A-Za-z0-9 &/\-(),:]{3,90}$", s):
        if s.endswith(".") and len(s) > 55:
            return False
        words = s.split()
        if len(words) <= 12:
            return s.isupper() or s.istitle() or bool(re.match(r"^\d+(\.\d+)*\s+[A-Z]", s))
    return False


def parse_pdf_to_blocks(pdf_path: Path | bytes, enable_ocr: bool = True) -> list[ParsedBlock]:
    """Parse PDF into section-grouped ParsedBlocks preserving page numbers and tables."""
    if isinstance(pdf_path, bytes):
        doc = fitz.open(stream=pdf_path, filetype="pdf")
        plumber_source: Path | None = None
    else:
        doc = fitz.open(str(pdf_path))
        plumber_source = Path(pdf_path)

    tables_by_page: dict[int, list[str]] = {}
    if plumber_source is not None:
        try:
            with pdfplumber.open(str(plumber_source)) as pdf:
                for idx, page in enumerate(pdf.pages, start=1):
                    extracted_tables = page.extract_tables() or []
                    rendered: list[str] = []
                    for tbl in extracted_tables:
                        rows = [" | ".join((c or "").replace("\n", " ").strip() for c in row) for row in tbl if any(row)]
                        if rows:
                            rendered.append("\n".join(rows))
                    if rendered:
                        tables_by_page[idx] = rendered
        except Exception as exc:
            logger.warning(
                "pdfplumber table extraction skipped",
                extra={"stage": "parsing", "extra_data": {"error": str(exc)}},
            )

    blocks: list[ParsedBlock] = []
    current_heading = "Document Overview"
    current_page = 1
    current_lines: list[str] = []
    current_has_table = False

    def flush() -> None:
        nonlocal current_lines, current_has_table
        body = "\n".join(current_lines).strip()
        if body:
            blocks.append(
                ParsedBlock(
                    section_heading=current_heading,
                    text=body,
                    page_number=current_page,
                    is_table=current_has_table,
                )
            )
        current_lines = []
        current_has_table = False

    try:
        for page_index in range(len(doc)):
            page_num = page_index + 1
            page = doc[page_index]
            page_text = (page.get_text("text") or "").strip()

            if len(page_text) < MIN_CHARS_FOR_NATIVE_TEXT and enable_ocr:
                ocr_text = ocr_pdf_page(page)
                if ocr_text:
                    logger.info(
                        "Used OCR fallback for scanned PDF page",
                        extra={"stage": "parsing", "extra_data": {"page": page_num, "chars": len(ocr_text)}},
                    )
                    page_text = ocr_text

            if not current_lines:
                current_page = page_num

            for raw_line in page_text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                if _looks_like_heading(line) and line != current_heading:
                    flush()
                    current_heading = line[:512]
                    current_page = page_num
                else:
                    current_lines.append(line)

            for tbl_text in tables_by_page.get(page_num, []):
                current_lines.append(tbl_text)
                current_has_table = True

        flush()
    finally:
        doc.close()

    return blocks
