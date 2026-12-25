"""Section-aware chunker emitting citation-bounded SectionChunk objects with SHA-256 hashes."""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy.orm import Session

from common.db import ParsedChunkORM, RawDocumentORM
from common.hashing import normalized_text_hash, sha256_text
from common.logging_utils import get_logger
from common.models import SectionChunk
from ingestion.storage import LocalObjectStore
from parsing.html_parser import ParsedBlock, parse_html_to_blocks
from parsing.pdf_parser import parse_pdf_to_blocks

logger = get_logger(__name__)


def parse_plain_text_to_blocks(raw_text: str) -> list[ParsedBlock]:
    """Parse structured plain text / markdown policy documents into section blocks."""
    blocks: list[ParsedBlock] = []
    current_heading = "Document Overview"
    current_lines: list[str] = []

    def flush() -> None:
        nonlocal current_lines
        body = "\n".join(current_lines).strip()
        if body:
            blocks.append(ParsedBlock(section_heading=current_heading, text=body, page_number=1))
        current_lines = []

    for line in raw_text.splitlines():
        m_md = re.match(r"^#{1,4}\s+(.+)$", line.strip())
        if m_md:
            flush()
            current_heading = m_md.group(1).strip()[:512]
        else:
            current_lines.append(line)
    flush()
    return blocks


def chunk_blocks(
    doc_id: str,
    blocks: list[ParsedBlock],
    *,
    max_chunk_chars: int = 3500,
    overlap_chars: int = 200,
) -> list[SectionChunk]:
    """Build deterministic citation-bounded chunks whose offsets point into the reconstructed doc text."""
    chunks: list[SectionChunk] = []
    cursor = 0

    for block in blocks:
        header_line = f"{block.section_heading}\n"
        full_block = header_line + block.text
        block_len = len(full_block)

        if block_len <= max_chunk_chars:
            start = cursor
            end = cursor + block_len
            excerpt_hash = sha256_text(full_block)
            chunk_id = f"{doc_id}__c{len(chunks):03d}__{normalized_text_hash(full_block)[:8]}"
            chunks.append(
                SectionChunk(
                    chunk_id=chunk_id,
                    doc_id=doc_id,
                    section_heading=block.section_heading,
                    page_number=block.page_number,
                    char_offset_start=start,
                    char_offset_end=end,
                    text=full_block,
                    excerpt_hash=excerpt_hash,
                    table_count=1 if block.is_table else 0,
                )
            )
        else:
            pos = 0
            while pos < block_len:
                slice_end = min(pos + max_chunk_chars, block_len)
                if slice_end < block_len:
                    # Prefer breaking on whitespace/newline boundary
                    nl = full_block.rfind("\n", pos + max_chunk_chars // 2, slice_end)
                    sp = full_block.rfind(" ", pos + max_chunk_chars // 2, slice_end)
                    boundary = max(nl, sp)
                    if boundary > pos:
                        slice_end = boundary
                piece = full_block[pos:slice_end]
                start = cursor + pos
                end = cursor + slice_end
                chunk_id = f"{doc_id}__c{len(chunks):03d}__{normalized_text_hash(piece)[:8]}"
                chunks.append(
                    SectionChunk(
                        chunk_id=chunk_id,
                        doc_id=doc_id,
                        section_heading=block.section_heading,
                        page_number=block.page_number,
                        char_offset_start=start,
                        char_offset_end=end,
                        text=piece,
                        excerpt_hash=sha256_text(piece),
                        table_count=1 if block.is_table else 0,
                    )
                )
                if slice_end >= block_len:
                    break
                pos = max(pos + 1, slice_end - overlap_chars)

        cursor += block_len + 2  # separator between blocks

    return chunks


def parse_document_bytes(doc_id: str, doc_format: str, raw_bytes: bytes, file_path: Path | None = None) -> list[SectionChunk]:
    fmt = doc_format.lower().lstrip(".")
    if fmt in {"html", "htm"}:
        blocks = parse_html_to_blocks(raw_bytes)
    elif fmt == "pdf":
        blocks = parse_pdf_to_blocks(file_path if file_path is not None else raw_bytes)
    else:
        blocks = parse_plain_text_to_blocks(raw_bytes.decode("utf-8", errors="replace"))
    return chunk_blocks(doc_id, blocks)


def parse_and_store_document(
    session: Session,
    object_store: LocalObjectStore,
    doc: RawDocumentORM,
    *,
    force: bool = False,
) -> list[SectionChunk]:
    """Idempotently parse a RawDocumentORM and store its SectionChunks in parsed_chunks."""
    existing = (
        session.query(ParsedChunkORM)
        .filter_by(doc_id=doc.doc_id)
        .order_by(ParsedChunkORM.char_offset_start.asc())
        .all()
    )
    if existing and not force:
        return [
            SectionChunk(
                chunk_id=c.chunk_id,
                doc_id=c.doc_id,
                section_heading=c.section_heading,
                page_number=c.page_number,
                char_offset_start=c.char_offset_start,
                char_offset_end=c.char_offset_end,
                text=c.chunk_text or "",
                excerpt_hash=c.excerpt_hash,
                table_count=c.table_count,
            )
            for c in existing
        ]

    if existing and force:
        session.query(ParsedChunkORM).filter_by(doc_id=doc.doc_id).delete()
        session.commit()

    abs_path = object_store.get_abs_path(doc.storage_path)
    raw_bytes = object_store.get_bytes(doc.storage_path)
    chunks = parse_document_bytes(doc.doc_id, doc.doc_format, raw_bytes, file_path=abs_path)

    for ch in chunks:
        session.add(
            ParsedChunkORM(
                chunk_id=ch.chunk_id,
                doc_id=ch.doc_id,
                section_heading=ch.section_heading,
                page_number=ch.page_number,
                char_offset_start=ch.char_offset_start,
                char_offset_end=ch.char_offset_end,
                excerpt_hash=ch.excerpt_hash,
                char_length=len(ch.text),
                table_count=ch.table_count,
                is_licensed_restricted=False,
                chunk_text=ch.text,
            )
        )
    session.commit()
    logger.info(
        "Parsed document into chunks",
        extra={"stage": "parsing", "extra_data": {"doc_id": doc.doc_id, "chunks": len(chunks)}},
    )
    return chunks
