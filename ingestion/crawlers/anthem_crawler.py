"""Elevance Health / Anthem Clinical UM Guideline crawler."""

from ingestion.crawlers.payer_fixture_crawler import CommercialPayerCrawler


class AnthemCrawler(CommercialPayerCrawler):
    payer_code = "ANTHEM"
