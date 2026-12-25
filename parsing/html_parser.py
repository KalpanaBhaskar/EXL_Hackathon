"""HTML policy parser using lxml to strip boilerplate and preserve headings & tables."""

from __future__ import annotations

import re
from dataclasses import dataclass

from lxml import html as lxml_html

BOILERPLATE_TAGS = {"script", "style", "nav", "footer", "aside", "noscript", "svg", "iframe", "form"}
HEADING_TAGS = {"h1", "h2", "h3", "h4"}


@dataclass(frozen=True)
class ParsedBlock:
    section_heading: str
    text: str
    page_number: int | None = None
    is_table: bool = False


def _clean_ws(text: str) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", text).strip()


def _table_to_text(table_el: lxml_html.HtmlElement) -> str:
    rows: list[str] = []
    for tr in table_el.xpath(".//tr"):
        cells = [_clean_ws(" ".join(c.itertext())) for c in tr.xpath("./th|./td")]
        cells = [c for c in cells if c]
        if cells:
            rows.append(" | ".join(cells))
    return "\n".join(rows)


def parse_html_to_blocks(raw_html: bytes | str) -> list[ParsedBlock]:
    """Parse HTML bytes/string into heading-grouped ParsedBlocks with boilerplate stripped."""
    if isinstance(raw_html, bytes):
        text = raw_html.decode("utf-8", errors="replace")
    else:
        text = raw_html

    doc = lxml_html.fromstring(text)
    for tag in BOILERPLATE_TAGS:
        for el in doc.xpath(f"//{tag}"):
            parent = el.getparent()
            if parent is not None:
                parent.remove(el)

    body_candidates = doc.xpath("//article | //main | //body")
    root = body_candidates[0] if body_candidates else doc

    blocks: list[ParsedBlock] = []
    current_heading = "Document Overview"
    current_parts: list[str] = []
    current_has_table = False

    def flush() -> None:
        nonlocal current_parts, current_has_table
        joined = "\n\n".join(p for p in current_parts if p).strip()
        if joined:
            blocks.append(
                ParsedBlock(
                    section_heading=current_heading,
                    text=joined,
                    page_number=1,
                    is_table=current_has_table,
                )
            )
        current_parts = []
        current_has_table = False

    def walk(node: lxml_html.HtmlElement) -> None:
        nonlocal current_heading, current_has_table
        tag = node.tag.lower() if isinstance(node.tag, str) else ""
        if tag in HEADING_TAGS:
            heading_txt = _clean_ws(" ".join(node.itertext()))
            if heading_txt:
                flush()
                current_heading = heading_txt[:512]
            return
        if tag == "table":
            tbl = _table_to_text(node)
            if tbl:
                current_parts.append(tbl)
                current_has_table = True
            return
        if tag in {"p", "li", "pre", "blockquote"}:
            txt = _clean_ws(" ".join(node.itertext()))
            if txt:
                prefix = "- " if tag == "li" else ""
                current_parts.append(f"{prefix}{txt}")
            return
        # Recurse into structural containers (div, section, ul, ol, etc.)
        for child in node:
            walk(child)

    walk(root)
    flush()

    if not blocks:
        fallback = _clean_ws(" ".join(root.itertext()))
        if fallback:
            blocks.append(ParsedBlock(section_heading="Document Body", text=fallback, page_number=1))
    return blocks
