"""Controlled live commercial payer crawler for explicit public-policy pilot URLs."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from common.db import RawDocumentORM
from ingestion.crawlers.payer_fixture_crawler import CommercialPayerCrawler
from ingestion.storage import StoreResult
from parsing.pdf_parser import parse_pdf_to_blocks


def extract_effective_date(raw_bytes: bytes, doc_format: str) -> str | None:
    """Extract a documented effective date without guessing from download time."""
    if doc_format.lower() == "pdf":
        try:
            text = "\n".join(
                block.text
                for block in parse_pdf_to_blocks(raw_bytes, enable_ocr=False)
            )
        except Exception:
            text = raw_bytes.decode("utf-8", errors="replace")
    else:
        text = raw_bytes.decode("utf-8", errors="replace")

    patterns = [
        r"Effective\s*Date\s*[:\-]?\s*(\d{2}[./-]\d{2}[./-]\d{4})",
        r"Effective\s*Date\s*[:\-]?\s*([A-Z][a-z]+\s+\d{1,2},?\s+\d{4})",
        r"\bEffective\s+(\d{2}[./-]\d{2}[./-]\d{4})",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if not match:
            continue
        raw = match.group(1).strip()
        for fmt in ("%m.%d.%Y", "%m/%d/%Y", "%m-%d-%Y", "%B %d, %Y", "%B %d %Y"):
            try:
                return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
    return None


class LiveCommercialPayerCrawler(CommercialPayerCrawler):
    """Load benchmark fixtures and, when explicitly configured, live public pilot URLs."""

    def crawl(self, session: Session, topics: list[str] | None = None) -> list[StoreResult]:
        results = super().crawl(session, topics=topics)
        topic_filter = set(topics) if topics else None

        live_specs: list[dict[str, Any]] = self.source_cfg.get("live_urls", []) or []
        for spec in live_specs:
            topic = str(spec["topic"])
            if topic_filter and topic not in topic_filter:
                continue

            url = str(spec["url"])
            policy_id = str(spec["policy_id"])
            policy_title = str(spec["title"])
            doc_format = str(spec.get("doc_format", "pdf")).lower().lstrip(".")
            raw_bytes = self.fetch_url(url)
            effective_date = extract_effective_date(raw_bytes, doc_format)

            result = self.store_document(
                session,
                policy_id=policy_id,
                policy_title=policy_title,
                policy_topic=topic,
                source_url=url,
                source_type="live_payer_web",
                doc_format=doc_format,
                raw_bytes=raw_bytes,
                effective_date=effective_date,
                robots_allowed=True,
                metadata={
                    "is_real_live_source": True,
                    "live_source_mode": "controlled_public_pilot",
                    "crawler_user_agent": self.user_agent,
                    "live_pilot": True,
                },
            )
            if effective_date:
                doc = session.get(RawDocumentORM, result.doc_id)
                if doc is not None and doc.effective_date != effective_date:
                    doc.effective_date = effective_date
                    session.commit()
            results.append(result)

        return results
