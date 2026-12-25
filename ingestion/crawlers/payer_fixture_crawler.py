"""Commercial payer benchmark fixture loader shared by UHC/Aetna/Cigna/Anthem/Humana crawlers.

Transparency note:
  Live commercial payer portals frequently block automated bots or render policies behind
  client-side JS/WAFs. Each payer crawler inherits BaseCrawler (robots.txt + rate limits)
  and loads transparently tagged `source_type='benchmark_fixture'` documents stored under
  `data/fixtures/payers/<PAYER>/`. Real Medicare baseline policies come directly from CMS API.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from ingestion.crawlers.base_crawler import BaseCrawler
from ingestion.storage import StoreResult

FIXTURES_ROOT = Path(__file__).resolve().parent.parent.parent / "data" / "fixtures" / "payers"


class CommercialPayerCrawler(BaseCrawler):
    """Config-driven crawler for commercial payers."""

    def crawl(self, session: Session, topics: list[str] | None = None) -> list[StoreResult]:
        topic_filter = set(topics) if topics else None
        payer_dir = FIXTURES_ROOT / self.payer_code.upper()
        results: list[StoreResult] = []
        if not payer_dir.exists():
            return results

        for meta_file in sorted(payer_dir.glob("*.json")):
            spec: dict[str, Any] = json.loads(meta_file.read_text(encoding="utf-8"))
            if topic_filter and spec["policy_topic"] not in topic_filter:
                continue
            doc_path = payer_dir / spec["content_file"]
            raw_bytes = doc_path.read_bytes()
            res = self.store_document(
                session,
                policy_id=spec["policy_id"],
                policy_title=spec["policy_title"],
                policy_topic=spec["policy_topic"],
                source_url=spec["source_url"],
                source_type=spec.get("source_type", "benchmark_fixture"),
                doc_format=spec.get("doc_format", doc_path.suffix.lstrip(".")),
                raw_bytes=raw_bytes,
                effective_date=spec.get("effective_date"),
                robots_allowed=True,
                metadata={
                    "is_real_live_source": False,
                    "benchmark_note": "Public-summary benchmark fixture simulating payer portal policy document.",
                    **spec.get("metadata", {}),
                },
            )
            results.append(res)
        return results
