"""Unit tests for Phase 4 parsing & chunking across 5 distinct document structures."""

from __future__ import annotations

from pathlib import Path

import fitz

from common.hashing import sha256_text
from parsing.chunker import chunk_blocks, parse_document_bytes
from parsing.html_parser import parse_html_to_blocks
from parsing.pdf_parser import parse_pdf_to_blocks


def test_html_strips_boilerplate_and_keeps_tables() -> None:
    html = """
    <html><head><style>.x{}</style><script>alert(1)</script></head>
    <body>
      <nav>Menu Home About</nav>
      <article>
        <h1>Sleep Studies Policy</h1>
        <h2>Coverage Criteria</h2>
        <p>Covered for suspected moderate to severe OSA.</p>
        <table>
          <tr><th>Code</th><th>PA Required</th></tr>
          <tr><td>95810</td><td>Yes</td></tr>
          <tr><td>95806</td><td>No</td></tr>
        </table>
        <h2>Diagnosis Codes</h2>
        <ul><li>G47.33</li><li>R06.83</li></ul>
      </article>
      <footer>Copyright 2026</footer>
    </body></html>
    """
    blocks = parse_html_to_blocks(html)
    joined = "\n".join(b.text for b in blocks)
    assert "alert(1)" not in joined
    assert "Menu Home" not in joined
    assert "Copyright 2026" not in joined
    assert "95810 | Yes" in joined
    assert "G47.33" in joined
    assert any(b.section_heading == "Coverage Criteria" and b.is_table for b in blocks)


def test_pdf_parser_with_generated_pdf(tmp_path: Path) -> None:
    pdf_path = tmp_path / "sample_policy.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 72), "Bariatric Surgery Policy")
    page.insert_text((50, 100), "Coverage Decision")
    page.insert_text((50, 120), "Roux-en-Y gastric bypass (43644) is covered when BMI >= 35 with comorbidity.")
    page.insert_text((50, 150), "Eligible Diagnoses")
    page.insert_text((50, 170), "E66.01 and Z68.41 require documentation of supervised weight loss.")
    doc.save(str(pdf_path))
    doc.close()

    blocks = parse_pdf_to_blocks(pdf_path, enable_ocr=False)
    assert len(blocks) >= 1
    full_text = " ".join(b.text for b in blocks)
    assert "43644" in full_text
    assert "E66.01" in full_text
    assert blocks[0].page_number == 1


def test_chunker_five_structures_and_hash_integrity() -> None:
    docs = [
        ("d1", "html", b"<html><body><h1>Title</h1><h2>Criteria</h2><p>Short body E66.01</p></body></html>"),
        ("d2", "html", ("<html><body><h2>Long Section</h2><p>" + ("word " * 1200) + "</p></body></html>").encode()),
        ("d3", "txt", b"# Policy A\nCovered with criteria.\n## Codes\n43644, 43775\n"),
        ("d4", "txt", b"Plain policy text with no markdown headings at all. Code 95810."),
        ("d5", "html", b"<html><body><h2>Table Only</h2><table><tr><td>81445</td><td>Covered</td></tr></table></body></html>"),
    ]
    for doc_id, fmt, payload in docs:
        chunks = parse_document_bytes(doc_id, fmt, payload)
        assert len(chunks) >= 1
        if doc_id == "d2":
            assert len(chunks) >= 2  # long section split cleanly with overlap
        for ch in chunks:
            assert ch.doc_id == doc_id
            assert ch.char_offset_end > ch.char_offset_start
            assert ch.excerpt_hash == sha256_text(ch.text)
            assert ch.section_heading
