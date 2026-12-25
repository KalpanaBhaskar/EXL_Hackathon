"""Humana Medical Coverage Policy crawler."""

from ingestion.crawlers.payer_fixture_crawler import CommercialPayerCrawler


class HumanaCrawler(CommercialPayerCrawler):
    payer_code = "HUMANA"
