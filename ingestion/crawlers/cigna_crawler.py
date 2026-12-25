"""Cigna Medical Coverage Policy crawler."""

from ingestion.crawlers.payer_fixture_crawler import CommercialPayerCrawler


class CignaCrawler(CommercialPayerCrawler):
    payer_code = "CIGNA"
