"""Crawler factory enabling config-driven execution across CMS and commercial payers."""

from __future__ import annotations

from pathlib import Path

from ingestion.crawlers.aetna_crawler import AetnaCrawler
from ingestion.crawlers.anthem_crawler import AnthemCrawler
from ingestion.crawlers.base_crawler import BaseCrawler, load_allowlist
from ingestion.crawlers.cigna_crawler import CignaCrawler
from ingestion.crawlers.cms_crawler import CMSCrawler
from ingestion.crawlers.humana_crawler import HumanaCrawler
from ingestion.crawlers.payer_fixture_crawler import CommercialPayerCrawler
from ingestion.crawlers.uhc_crawler import UHCCrawler

CRAWLER_REGISTRY: dict[str, type[BaseCrawler]] = {
    "CMS_MEDICARE": CMSCrawler,
    "UHC": UHCCrawler,
    "AETNA": AetnaCrawler,
    "CIGNA": CignaCrawler,
    "ANTHEM": AnthemCrawler,
    "HUMANA": HumanaCrawler,
}


def get_crawler(payer_code: str, allowlist_path: Path | None = None) -> BaseCrawler:
    """Return crawler for payer_code; falls back to config-driven CommercialPayerCrawler for a 6th payer."""
    key = payer_code.upper()
    cls = CRAWLER_REGISTRY.get(key)
    if cls is not None:
        return cls(allowlist_path=allowlist_path)
    allowlist = load_allowlist(allowlist_path) if allowlist_path is not None else load_allowlist()
    if key in allowlist.get("sources", {}):
        dynamic_cls = type(f"{key}Crawler", (CommercialPayerCrawler,), {"payer_code": key})
        return dynamic_cls(allowlist_path=allowlist_path)
    raise ValueError(f"Unknown payer '{payer_code}'. Register it in ingestion/config/allowed_sources.yaml.")
